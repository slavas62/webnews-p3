# -*- coding: utf-8 -*-

from django.db import transaction
from datetime import datetime
from decimal import Decimal
from .models import Alerts, AlertsType, AlertsGeocode
from django.contrib.gis.gdal import DataSource, OGRGeometry
from django.contrib.gis.geos import GEOSGeometry, fromstr

import logging
import ssl

import urllib, json, re
from urllib.parse import urlparse, urljoin
import xml.etree.ElementTree as ET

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
        for type in AlertsType.objects.all():
            try:
                xml = urllib.request.urlopen(type.url).read().decode("utf-8")
                root = ET.fromstring(xml)
            except Exception as e:
                self.logger.error('Ошибка загрузки новостей %s. %s' % (type.url, str(e)))
                return

            self.update_records(type.id, type.name, root)


class AlertsDBLoader(DBLoader):

    LOGGER_NAME = 'update.alerts.dbloader'

    def __init__(self):
        self.logger = logging.getLogger(self.LOGGER_NAME)
        self.logger.setLevel(logging.INFO)
    
    def f(self, x):
        return {
            u'ве'   : u'ва',
            u'вы'   : u'ва',
            u'вых'  : u'вы',
            u'вове' : u'вов',
            u'ей'   : u'ия',
            u'бе'   : u'б',
            u'ре'   : u'р',
            u'се'   : u'с',
            u'не'   : u'н',
            u'ке'   : u'к',
            u'жья'  : u'г',
            u'жье'  : u'г',
            u'жью'  : u'г',
            u'ии'   : u'ия',
            u'ию'   : u'ия',
            u'ине'  : u'ина',
            u'ину'  : u'ина',
            u'ины'  : u'ина',
            u'йский': u'й',
            u'кове' : u'ков',
            u'КНДР' : u'Северная Корея',
            u'КНР'  : u'Китай',
            u'Киеве': u'Киев',
            u'Киева': u'Киев',
            u'Киеву': u'Киев',
            u'Рады' : u'Киев',
            u'Раду' : u'Киев',
            u'Раде' : u'Киев',
            u'Радой': u'Киев',
            u'Кубе' : u'Куба',
            u'Кубы' : u'Куба',
            u'Кубу' : u'Куба',
            u'Кубой': u'Куба',
            u'иевом': u'иев',
            u'лае'  : u'лай',
            u'льше' : u'льша',
            u'льшу' : u'льша',
            u'льшы' : u'льша',
            u'льшей': u'льша',
            u'лья'  : u'ль',
            u'лье'  : u'ль',
            u'лью'  : u'ль',
            u'опе'  : u'опа',
            u'опу'  : u'опа',
            u'опы'  : u'опа',
            u'ой'   : u'а',
            u'ом'   : u' ',
            u'ире'  : u'ир',
            u'иле'  : u'иль',
            u'овке' : u'овка',
            u'овку' : u'овка',
            u'овкой': u'овка',
            u'руси' : u'русь',
            u'скому': u'ский',
            u'ского': u'ский',
            u'ском' : u'ский',
            u'ским' : u'ская',
            u'ские' : u'ская',
            u'ской' : u'ская',
            u'скую' : u'ская',
            u'ске'  : u'ск',
            u'ска'  : u'ск',
            u'ску'  : u'ск',
            u'США'  : u'USA',
            u'таном': u'тан',
            u'тану' : u'тан',
            u'тане' : u'тан',
            u'тана' : u'тан',
            u'тае'  : u'тай',
            u'ула'  : u'ул',
            u'цком' : u'цкий',
            u'цкой' : u'цкая',
            u'цкий' : u'цкая',
            u'цкие' : u'цкая',
            u'цкую' : u'цкая',
            u'цке'  : u'цк',
            u'цка'  : u'цк',
            u'цку'  : u'цк',
        }.get(x, False)

    def word_end_correct(self, word):
        n = -5

        while n < 0:
            ende = self.f(word[n:])
            if (ende):
                word = word.replace(word[n:], ende)
                return word

            n = n + 1

        return word

    def get_url_geocode(self):
        for rec in AlertsGeocode.objects.all():
            if (rec.active):
                return rec

        return None

    def coords_from_title(self, title):
        rec = self.get_url_geocode()
        url = rec.url
        key = rec.key_name
        api = rec.key_api
        par = rec.par_name
        crp = rec.crd_path.split(',') # путь к координатам в возвращаемом JSON-е 

        if (key):
            url = url + key + '=' + api + '&' # добавляем в запрос геокодирования параметр ключа api

        title = re.sub(r'[<b>\/,:;.#%!@*«»&quot]+', '', title) # удаляем все не буквенные символы
        words = title.split(' ')
        del words[0] # удаляем первое слово описания

        print(title)

        point = 'POINT(37.6 55.7)'
        pathlen = len(crp) - 2
        for word in words: # добавляем в запрос геокодирования значение параметра в виде поскового контекста
            if (len(word) > 2 and word[0].isupper()):
                if(word.find('COVID') >= 0):
                    continue
                
                search = self.word_end_correct(word)

                if title.find(u'округ') > 0:
                    search = search + u' округ'
                if title.find(u'област') > 0:
                    search = search + u' область'
                if title.find(u'район') > 0:
                    search = search + u' район'
                if title.find(u'край') > 0:
                    search = search + u' край'
                if title.find(u'крае') > 0:
                    search = search + u' край'
                if title.find(u'штат') > 0:
                    search = u'штат ' + search
                if title.find(u'Дальнего') > 0:
                    search = search + u' Востока'
                if title.find(u'острова') > 0:
                    search = search + u' острова'

                urlword = url + urllib.parse.urlencode({par: search.encode('utf-8')})
                print('%s (%s) %s' % (word, search, urlword))

                try:
                    ctx = ssl.create_default_context()
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                    
                    resp = urllib.request.urlopen(urlword, context=ctx).read().decode("utf-8") # посылаем запрос с поисковым контекстом
                    data = json.loads(resp)

                    if data:
                        n = 0
                        while n < pathlen and len(data) > 0:
                            if crp[n] == '0':
                                data = data[0]
                            else:
                                data = data[crp[n]]
                            n = n + 1

                    if len(data) > 0:
                        if (crp[n] == crp[n + 1]): # если координаты строчные
                            crd = data[crp[n]].split(' ')
                            point = 'POINT(' + crd[0] + ' ' + crd[1] + ')' # парсим строчные координаты новости из полученного ответа
                        else:    
                            if (crp[n] == '0' and crp[n + 1] == '1'):    # парсим координаты новости из полученного ответа
                                point = 'POINT(' + str(data[0]) + ' ' + str(data[1]) + ')' 
                            else:
                                point = 'POINT(' + str(data[crp[n]]) + ' ' + str(data[crp[n + 1]]) + ')'

                        print(GEOSGeometry(point))
                        break

                except urllib.HTTPError as err:
                    self.logger.error(u'Ошибка геокодирования новости %s' % (err.code))

        return GEOSGeometry(point)

    def news_from_alerts(self, newsid, name, child):
        newstr = ET.tostring(child, encoding='unicode', method='xml')
        beg = newstr.find("url=") + 4
        end = newstr.find('ct=ga') - 5
        if end < 0:
            end = newstr.find('" />')

        urlsou = newstr[beg:end]  # url источника новости

        geocod = self.coords_from_title(child[1].text) # координаты новости из заголовка (child[1].text)
#        geocod = self.coords_from_title(child[5].text) # координаты новости из описания (child[5].text)
        if child[5].text and geocod == GEOSGeometry('POINT(37.6 55.7)'):
            geocod = self.coords_from_title(child[5].text) # координаты новости из краткого описания (child[5].text)

        print('-------------------------------------------------------------------------------------------------------')
        data = {
            'tagid': child[0].text,    # Идентификационный номер тэга новости
            'title': child[1].text,    # Заголовок новости
            'url': urlsou,             # Ссылка на источник новости
            'date_pub': child[3].text, # Дата публиакации новости
            'date_upd': child[4].text, # Дата добавления новости в архив
            'content': child[5].text,  # Краткое содержание новости
            'autor':  child[6].text,   # Автор новости
            'type_name': name,         # Название новостного события
            'type_id': newsid,         # Тип новостного события
            'geom': geocod,            # Координаты события
        }

        if (data['geom'] == GEOSGeometry('POINT(37.6 55.7)')):
            return data['geom']

        try:
#            news = Alerts.objects.get(title=data['title'], date_pub=data['date_pub'])
            news_exist = Alerts.objects.get(tagid=data['tagid'])
            if news_exist:
                return news_exist, True

        except Alerts.DoesNotExist:
            pass

        return Alerts.objects.get_or_create(**data)
