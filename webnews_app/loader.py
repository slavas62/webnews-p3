# -*- coding: utf-8 -*-

from django.db import transaction
from datetime import datetime
from django.utils import timezone
from decimal import Decimal
from .models import Alerts, AlertsType, AlertsGeocode, StopWord
from django.contrib.gis.gdal import DataSource, OGRGeometry
from django.contrib.gis.geos import GEOSGeometry, fromstr

import logging
import ssl
import http.client
import time
import socket

import urllib, json, re
import urllib.request
from urllib.parse import urlparse, urljoin
import xml.etree.ElementTree as ET

import pymorphy3
import html

class DBLoader(object):

    LOGGER_NAME = 'update.abstract.dbloader'

    def __init__(self):
        self.logger = logging.getLogger(self.LOGGER_NAME)
        self.logger.setLevel(logging.INFO)

    @transaction.atomic
    def update_records(self, newsid, name, root):
        self.logger.info(u'Добавляем новые записи в БД для блока ' + root[1].text)

        for child in root:
            if ('entry' in child.tag):
                self.news_from_alerts(newsid, name, child)

        self.logger.info('Update news ' + root[1].text + ' done.')

    def update(self):
        for type in AlertsType.objects.filter(active=True): #all():
            try:
                xml = urllib.request.urlopen(type.url, timeout=10).read().decode("utf-8")
                root = ET.fromstring(xml)
            except Exception as e:
                self.logger.error('Ошибка загрузки новостей %s. %s' % (type.url, str(e)))
                return

            self.update_records(type.id, type.name, root)


class AlertsDBLoader(DBLoader):

    LOGGER_NAME = 'update.alerts.dbloader'

    def __init__(self):
        super().__init__()
        self.logger = logging.getLogger(self.LOGGER_NAME)
        self.logger.setLevel(logging.INFO)
        self.morph = pymorphy3.MorphAnalyzer()

        # Получаем список активных стоп-слов из БД
        raw_stop_words = list(
            StopWord.objects.filter(is_active=True).values_list("word", flat=True)
        )

        # raw_stop_words = ['СВО', 'COVID', 'ВСУ', 'Путин', 'Трамп', 'Володин']
        self.stop_words = {self.word_end_correct(w) for w in raw_stop_words}

    def word_end_correct(self, name):
        """
        Приводит любое название (одно слово или словосочетание)
        к начальной форме (именительный падеж, единственное число).
        """
        if not hasattr(self, "morph"):
            self.morph = pymorphy3.MorphAnalyzer()

        words = name.split()
        normal_words = [self.morph.parse(word)[0].normal_form for word in words]
        return ' '.join(normal_words)

    def get_url_geocode(self):
        for rec in AlertsGeocode.objects.all():
            if rec.active:
                return rec
        return None

    def is_valid_toponym(self, word: str) -> bool:
        """
        Проверяет, подходит ли слово на роль топонима:
        - длиннее 2 символов;
        - начинается с заглавной буквы;
        - не написано целиком КАПСОМ (отсекает СВО, МВД, ФСБ, ТАСС и др.);
        - не содержит латиницу (отсекает COVID, NATO, бренды) и цифры (Т-34, ФЗ-44).
        """
        if len(word) <= 2 or not word[0].isupper() or word.isupper():
            return False
        if re.search(r'[a-zA-Z\d]', word):
            return False
        return True

    def coords_from_title(self, title):
        point = 'POINT(37.6 55.7)'
        search = ''
        if not title:
            return GEOSGeometry(point), search

        rec = self.get_url_geocode()
        if not rec:
            self.logger.error(u'Активный сервис геокодирования не найден в БД')
            return GEOSGeometry(point), search
        url = rec.url
        key = rec.key_name
        api = rec.key_api
        par = rec.par_name
        crp = rec.crd_path.split(',')  # путь к координатам в возвращаемом JSON-е

        if key:
            url = url + key + '=' + api + '&'  # добавляем в запрос геокодирования параметр ключа api

        # Удаляем теги и небуквенные символы (дефис сохраняем для названий вроде Ростов-на-Дону)
        title = re.sub(r'[<b>\/,:;.#%!@*«»&quot]+', '', title)
        words = title.split()
        print(title)

        pathlen = len(crp) - 2
        skip_next = False  # Флаг пропуска второго слова, если оно уже склеено с первым

        # Начинаем со второго слова (индекс 1), пропуская первое слово заголовка
        for i in range(1, len(words)):
            if skip_next:
                skip_next = False
                continue

            word = words[i]
            if self.is_valid_toponym(word):
                candidate = self.word_end_correct(word)
                if candidate in self.stop_words:
                    continue

                # 1. Склеиваем названия из двух слов с заглавной буквы (например, Нижний Новгород)
                if i + 1 < len(words):
                    next_raw = words[i + 1]
                    if self.is_valid_toponym(next_raw):
                        next_norm = self.word_end_correct(next_raw)
                        if next_norm not in self.stop_words:
                            candidate = candidate + ' ' + next_norm
                            word = word + ' ' + next_raw
                            skip_next = True
                '''
                # 2. Добавляем тип географического объекта, только если он стоит рядом с названием
                next_idx = i + 2 if skip_next else i + 1
                next_word = self.word_end_correct(words[next_idx]) if next_idx < len(words) else ''
                prev_word = self.word_end_correct(words[i - 1]) if i - 1 >= 0 else ''

                if next_word in (u'округ', u'область', u'район', u'край', u'республика', u'остров', u'острова'):
                    candidate = candidate + ' ' + next_word
                elif prev_word in (u'округ', u'область', u'район', u'край', u'республика', u'штат'):
                    candidate = prev_word + ' ' + candidate
                '''
                urlword = url + urllib.parse.urlencode({par: candidate.encode('utf-8')})
                print('%s (%s) %s' % (word, candidate, urlword))

                try:
                    ctx = ssl.create_default_context()
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE

                    req = urllib.request.Request(
                        urlword,
                        headers={
                            "User-Agent": "webnews_app/2.0 (slavas62@gmail.com)",
                            "Connection": "close"
                        }
                    )

                    resp = None
                    for attempt in range(3):
                        try:
                            with urllib.request.urlopen(req, context=ctx, timeout=10) as response:
                                resp = response.read().decode("utf-8")
                                break
                        except (http.client.RemoteDisconnected, urllib.error.URLError, socket.timeout, TimeoutError) as e:
                            print(f"Попытка {attempt + 1} не удалась: {e}")
                            time.sleep(5)  # Обязательная пауза перед повтором по правилам OSM

                    if resp:
                        data = json.loads(resp)
                    else:
                        data = []
                        print(f"Не удалось получить ответ от сервера для {urlword}")

                    if data:
                        n = 0
                        while n < pathlen and len(data) > 0:
                            if crp[n] == '0':
                                data = data[0]
                            else:
                                data = data[crp[n]]
                            n = n + 1

                    if len(data) > 0:
                        if crp[n] == crp[n + 1]:  # если координаты строчные
                            crd = data[crp[n]].split(' ')
                            point = 'POINT(' + crd[0] + ' ' + crd[1] + ')'
                        else:
                            if crp[n] == '0' and crp[n + 1] == '1':
                                point = 'POINT(' + str(data[0]) + ' ' + str(data[1]) + ')'
                            else:
                                point = 'POINT(' + str(data[crp[n]]) + ' ' + str(data[crp[n + 1]]) + ')'

                        search = candidate  # Фиксируем найденный топоним только при успешном ответе геокодера
                        print(GEOSGeometry(point))
                        break

                except urllib.error.HTTPError as err:
                    self.logger.error(u'Ошибка геокодирования новости %s' % (err.code))

        return GEOSGeometry(point), search

    def news_from_alerts(self, newsid, name, child):
        newstr = ET.tostring(child, encoding='unicode', method='xml')
        beg = newstr.find("url=") + 4
        end = newstr.find('ct=ga') - 5
        if end < 0:
            end = newstr.find('" />')

        urlsou = newstr[beg:end]  # url источника новости

        geocod, search = self.coords_from_title(child[1].text)  # координаты новости из заголовка (child[1].text)
        if child[5].text and geocod == GEOSGeometry('POINT(37.6 55.7)'):
            geocod, search = self.coords_from_title(child[5].text)  # координаты новости из краткого описания (child[5].text)

        if not search:  # выходим, если поисковый контекст не определен (пустая строка или None)
            return None

        print('-------------------------------------------------------------------------------------------------------')
        raw_autor = child[6].text if len(child) > 6 else ''
        raw_title = html.unescape(child[1].text or '')
        raw_content = html.unescape(child[5].text if len(child) > 5 and child[5].text else '')

        data = {
            'tagid': child[0].text,                                      # Идентификационный номер тэга новости
            'title': f'Контекст [{search}] - {raw_title}',               # Заголовок новости (защита от None)
            'url': urlsou,                                               # Ссылка на источник новости
            'date_pub': child[3].text,                                   # Преобразуем строку в datetime с часовым поясом
            'date_upd': timezone.now(),                                  # Текущая дата и время добавления в архив
            'content': raw_content,                                      # Краткое содержание новости
            'autor': raw_autor,                                          # Автор новости
            'type_name': name,                                           # Название новостного события
            'type_id': newsid,                                           # Тип новостного события (ForeignKey ID)
            'geom': geocod,                                              # Координаты события (GEOSGeometry)
        }

        if data['geom'] == GEOSGeometry('POINT(37.6 55.7)'):
            return data['geom']

        try:
            news_exist = Alerts.objects.get(tagid=data['tagid'])
            if news_exist:
                return news_exist, True
        except Alerts.DoesNotExist:
            pass

        return Alerts.objects.get_or_create(**data)
