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
        for type in AlertsType.objects.filter(active=True):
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
        self.stop_words_map = {}
        self.load_stop_words()

    def load_stop_words(self):
        """Загружает активные стоп-слова и их ассоциированные города из БД."""
        raw_stop_records = StopWord.objects.filter(is_active=True).values_list("word", "city")
        self.stop_words_map = {}
        for w, city in raw_stop_records:
            if w:
                norm_w = self.word_end_correct(w)
                self.stop_words_map[norm_w] = city.strip() if city else ''

    def update(self):
        self.load_stop_words()
        super().update()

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
        - не содержит латиницу (COVID, NATO, бренды) и цифры (Т-34, ФЗ-44).
        """
        if len(word) <= 2 or not word[0].isupper() or word.isupper():
            return False
        if re.search(r'[a-zA-Z\d]', word):
            return False
        return True

    def normalize_geo_phrase(self, toponym_raw: str, type_raw: str) -> str:
        """
        Приводит топоним и тип объекта к естественному виду в именительном падеже:
        - Если топоним прилагательное ('Воронежской', 'области') -> 'Воронежская область'
        - Если топоним существительное ('Карелия', 'республике') -> 'республика Карелия'
        """
        type_parsed = self.morph.parse(type_raw)[0]
        type_nom = type_parsed.inflect({'nomn'})
        type_result = type_nom.word if type_nom else self.word_end_correct(type_raw)

        toponym_parsed = self.morph.parse(toponym_raw)[0]

        if 'ADJF' in toponym_parsed.tag and type_nom:
            grammemes = {'nomn', type_nom.tag.number}
            if type_nom.tag.number == 'sing' and type_nom.tag.gender:
                grammemes.add(type_nom.tag.gender)

            toponym_agreed = toponym_parsed.inflect(grammemes)
            toponym_result = toponym_agreed.word.capitalize() if toponym_agreed else toponym_raw.capitalize()
            return f"{toponym_result} {type_result}"

        toponym_nom = toponym_parsed.inflect({'nomn'})
        toponym_result = toponym_nom.word.capitalize() if toponym_nom else toponym_raw.capitalize()
        return f"{type_result} {toponym_result}"

    def format_toponym_case(self, text: str) -> str:
        """
        Приводит топоним к красивому регистру:
        - Первая буква всей строки всегда заглавная ('Республика Карелия').
        - Части составных названий и слов через дефис пишутся с заглавной,
          кроме предлогов/союзов ('Ростов-на-Дону', 'Санкт-Петербург', 'Нижний Новгород').
        """
        if not text:
            return ''

        minor_words = {'на', 'в', 'во', 'и', 'у', 'по', 'над', 'под', 'при', 'о', 'об', 'с', 'со', 'за', 'из'}
        geo_types = {'округ', 'область', 'район', 'край', 'республика', 'остров', 'острова', 'штат'}

        words = text.split()
        formatted_words = []

        for idx, word in enumerate(words):
            parts = word.split('-')
            formatted_parts = []
            for p_idx, part in enumerate(parts):
                low = part.lower()
                if idx == 0 and p_idx == 0:
                    formatted_parts.append(low.capitalize())
                elif low in minor_words or low in geo_types:
                    formatted_parts.append(low)
                else:
                    formatted_parts.append(low.capitalize())

            formatted_words.append('-'.join(formatted_parts))

        return ' '.join(formatted_words)

    def coords_from_title(self, title):
        point = 'POINT(37.6 55.7)'
        search = ''
        geocode_url = ''
        if not title:
            return GEOSGeometry(point), search, geocode_url

        rec = self.get_url_geocode()
        if not rec:
            self.logger.error(u'Активный сервис геокодирования не найден в БД')
            return GEOSGeometry(point), search, geocode_url
        url = rec.url
        key = rec.key_name
        api = rec.key_api
        par = rec.par_name
        crp = rec.crd_path.split(',')  # путь к координатам в возвращаемом JSON-е

        if key:
            url = url + key + '=' + api + '&'  # добавляем в запрос геокодирования параметр ключа api

        # 1. Декодируем HTML-сущности, чистим теги и лишние символы, оставляя . ! ? для границ предложений
        title = html.unescape(title)
        title = re.sub(r'<[^>]+>', '', title)
        title = re.sub(r'[\/,:;#%@*«»"\']+', '', title)

        # 2. Делим текст на отдельные предложения
        sentences = re.split(r'[.!?]+', title)

        pathlen = len(crp) - 2
        geo_types = {'округ', 'область', 'район', 'край', 'республика', 'остров', 'острова', 'штат'}
        found_coords = False

        # 3. Проходим по каждому предложению отдельно
        for sentence in sentences:
            words = sentence.strip().split()
            if len(words) <= 1:
                continue

            skip_count = 0

            # Начинаем со второго слова (индекс 1) В КАЖДОМ предложении
            for i in range(1, len(words)):
                if skip_count > 0:
                    skip_count -= 1
                    continue

                word = words[i]
                if not self.is_valid_toponym(word):
                    continue

                candidate = self.word_end_correct(word)
                if candidate in self.stop_words_map:
                    continue

                # 1. Склеиваем названия из двух слов с заглавной буквы (например, Нижний Новгород)
                has_second_word = False
                if i + 1 < len(words):
                    next_raw = words[i + 1]
                    if self.is_valid_toponym(next_raw):
                        next_norm = self.word_end_correct(next_raw)
                        if next_norm not in self.stop_words_map:
                            candidate = f"{candidate} {next_norm}"
                            word = f"{word} {next_raw}"
                            skip_count += 1
                            has_second_word = True

                # 2. Добавляем тип географического объекта с согласованием
                next_idx = i + 2 if has_second_word else i + 1
                next_raw_type = words[next_idx] if next_idx < len(words) else ''
                prev_raw_type = words[i - 1] if i - 1 >= 0 else ''

                next_norm_type = self.word_end_correct(next_raw_type) if next_raw_type else ''
                prev_norm_type = self.word_end_correct(prev_raw_type) if prev_raw_type else ''

                if next_norm_type in geo_types:
                    if has_second_word:
                        candidate = f"{candidate} {next_norm_type}"
                    else:
                        candidate = self.normalize_geo_phrase(word, next_raw_type)
                    word = f"{word} {next_raw_type}"
                    skip_count += 1

                elif prev_norm_type in geo_types:
                    if has_second_word:
                        candidate = f"{prev_norm_type} {candidate}"
                    else:
                        candidate = self.normalize_geo_phrase(word, prev_raw_type)
                    word = f"{prev_raw_type} {word}"

                urlword = url + urllib.parse.urlencode({par: candidate.encode('utf-8')})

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
                            time.sleep(5)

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
                        if crp[n] == crp[n + 1]:
                            crd = data[crp[n]].split(' ')
                            point = 'POINT(' + crd[0] + ' ' + crd[1] + ')'
                        else:
                            if crp[n] == '0' and crp[n + 1] == '1':
                                point = 'POINT(' + str(data[0]) + ' ' + str(data[1]) + ')'
                            else:
                                point = 'POINT(' + str(data[crp[n]]) + ' ' + str(data[crp[n + 1]]) + ')'

                        search = self.format_toponym_case(candidate)
                        geocode_url = urlword
                        print(GEOSGeometry(point))
                        found_coords = True
                        break

                except urllib.error.HTTPError as err:
                    self.logger.error(u'Ошибка геокодирования новости %s' % (err.code))

            if found_coords:
                break

        return GEOSGeometry(point), search, geocode_url

    def fallback_from_stopwords(self, *texts):
        """
        Запасной поиск: если реальный топоним не найден (был бы 'По умолчанию'),
        ищет в текстах стоп-слово с указанным городом (city) в модели StopWord
        и возвращает (GEOSGeometry, search).
        """
        default_point = GEOSGeometry('POINT(37.6 55.7)')
        replacement_city = ''

        for text in texts:
            if not text:
                continue

            clean_text = html.unescape(text)
            clean_text = re.sub(r'<[^>]+>', '', clean_text)
            clean_text = re.sub(r'[\/,:;#%@*«»"\'.!?]+', ' ', clean_text)
            words = clean_text.split()

            for i in range(len(words)):
                norm_word = self.word_end_correct(words[i])

                # 1. Проверяем фразу из 2 слов (например, "Владимир Путин")
                if i + 1 < len(words):
                    two_words = f"{norm_word} {self.word_end_correct(words[i + 1])}"
                    if two_words in self.stop_words_map and self.stop_words_map[two_words]:
                        replacement_city = self.stop_words_map[two_words]
                        break

                # 2. Проверяем одиночное слово (например, "СВО", "ВСУ", "Путин")
                if norm_word in self.stop_words_map and self.stop_words_map[norm_word]:
                    replacement_city = self.stop_words_map[norm_word]
                    break

            if replacement_city:
                break

        if not replacement_city:
            return default_point, '', ''

        # Геокодируем найденный город замены (добавляем слово в начало, чтобы coords_from_title не пропустил его как индекс 0)
        geocod, search, geocode_url = self.coords_from_title(f"Город {replacement_city}")
        if not search:
            search = self.format_toponym_case(replacement_city)
        return geocod, search, geocode_url

    def news_from_alerts(self, newsid, name, child):
        newstr = ET.tostring(child, encoding='unicode', method='xml')
        beg = newstr.find("url=") + 4
        end = newstr.find('ct=ga') - 5
        if end < 0:
            end = newstr.find('" />')

        urlsou = newstr[beg:end]  # url источника новости

        default_point = GEOSGeometry('POINT(37.6 55.7)')
        raw_autor = child[6].text if len(child) > 6 and child[6].text else ''
        raw_title = html.unescape(child[1].text or '')
        raw_content = html.unescape(child[5].text if len(child) > 5 and child[5].text else '')

        # 1. Ищем реальный топоним в заголовке, затем в кратком описании
        geocod, search, geocode_url = self.coords_from_title(raw_title)
        if raw_content and not search:
            geocod, search, geocode_url = self.coords_from_title(raw_content)

        # 2. Если реальный топоним не найден — пробуем заменить по стоп-словам
        if not search:
            geocod, search, geocode_url = self.fallback_from_stopwords(raw_title, raw_content)

        # 3. Если и по стоп-словам ничего не подошло — ставим 'По умолчанию'
        if not search:
            search = 'По умолчанию'
            geocod = default_point
            geocode_url = ''

        full_title = f'[{search}] - {raw_title}'
        '''
        data = {
            'tagid': (child[0].text or '')[:200],                        # Идентификационный номер тэга новости
            'title': full_title[:200],                                   # Заголовок новости (защита от переполнения 200 символов)
            'url': (urlsou or '')[:200],                                 # Ссылка на источник новости (защита от лимита URLField=200)
            'url_search': urlword,                                       # Поисковый запрос
            'date_pub': child[3].text,                                   # Дата публикации
            'date_upd': timezone.now(),                                  # Текущая дата и время добавления в архив
            'content': raw_content,                                      # Краткое содержание новости
            'autor': raw_autor[:200],                                    # Автор новости
            'type_name': (name or '')[:200],                             # Название новостного события
            'type_id': newsid,                                           # Тип новостного события (ForeignKey ID)
            'geom': geocod,                                              # Координаты события (GEOSGeometry)
        }
        '''
        data = {
            'tagid': child[0].text,                          # Идентификационный номер тэга новости
            'title': full_title,                             # Заголовок новости
            'url': urlsou,                                   # Ссылка на источник новости
            'url_search': urllib.parse.unquote(geocode_url), # Поисковый запрос
            'date_pub': child[3].text,                       # Дата публикации
            'date_upd': timezone.now(),                      # Текущая дата и время добавления в архив
            'content': raw_content,                          # Краткое содержание новости
            'autor': raw_autor,                              # Автор новости
            'type_name': name,                               # Название новостного события
            'type_id': newsid,                               # Тип новостного события (ForeignKey ID)
            'geom': geocod,                                  # Координаты события (GEOSGeometry)
        }

        try:
            news_exist = Alerts.objects.get(tagid=data['tagid'])
            if news_exist:
                return news_exist, True
        except Alerts.DoesNotExist:
            pass

        print('%s' % (full_title))
        print('%s' % (urllib.parse.unquote(geocode_url)))

        return Alerts.objects.get_or_create(**data)
