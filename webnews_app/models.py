# -*- coding: utf-8 -*-
from __future__ import unicode_literals

from django.db import models
from django.contrib.gis.db import models
from django.contrib.gis.geos import *

# Create your models here.

class AlertsType(models.Model):
    name = models.CharField("тип оповещения", max_length=50)
    url = models.CharField("адрес", max_length=255, help_text='адрес источника оповещения')
    active = models.BooleanField("активный", default=True, help_text='активность источника оповещения')

    def __str__(self):
        return self.name

    def __unicode__(self):
        return self.name

    class Meta:
        verbose_name = 'тип оповещения'
        verbose_name_plural = 'типы оповещений'
        managed = True


class Alerts(models.Model):
    tagid = models.CharField('номер', max_length=255)
    type = models.ForeignKey(AlertsType, verbose_name="тип", on_delete=models.CASCADE)
    type_name = models.CharField('событие', max_length=64, default=False)
    url = models.URLField('ссылка', max_length=1024, null=True, blank=True, help_text='адрес источника')
    url_search = models.URLField('запрос', max_length=1024, null=True, blank=True, help_text='поисковый запрос')
    date_pub = models.DateTimeField('дата публикации', null=True, blank=True)
    date_upd = models.DateTimeField('дата добавления', null=True, blank=True)
    title = models.TextField("заголовок", max_length=1024, null = True, blank = True)
    content = models.TextField("краткое описание", max_length=1024, null = True, blank = True)
    autor = models.CharField("автор", max_length=255, null = True, blank = True)
    geom = models.PointField(srid=4326, null=True, blank=True, verbose_name='координаты события')

    def __str__(self):
        return self.tagid

    def __unicode__(self):
        return self.tagid
    
    class Meta:
        verbose_name = 'оповещение'
        verbose_name_plural = 'оповещения'
        managed = True


class AlertsGeocode(models.Model):
    name = models.CharField("сервис геокодирования", max_length=50)
    url = models.CharField("адрес", max_length=512, help_text='адрес сервиса геокодирования')
    key_name = models.CharField("название ключа", max_length=16, blank = True, help_text='название ключа доступа к сервису геокодирования')
    key_api = models.CharField("значение ключа", max_length=255, blank = True, help_text='ключ доступа к сервису геокодирования')
    par_name = models.CharField("параметр", max_length=64, blank = True, help_text='название параметра запроса с передаваемым контекстом для геокодирования')
    crd_path = models.CharField("координаты", max_length=255, blank = True, help_text='путь к координатам точки в ответе запроса')
    active = models.BooleanField("активный", default=False, help_text='активность сервиса геокодирования')

    def __str__(self):
        return self.name

    def __unicode__(self):
        return self.name

    class Meta:
        verbose_name = 'сервис геокодирования'
        verbose_name_plural = 'сервисы геокодирования'
        managed = True

class StopWord(models.Model):
    word = models.CharField(max_length=48, unique=True, verbose_name="Стоп-слово")
    city = models.CharField(max_length=48, null=True, blank=True, verbose_name="Название", help_text='Ассоциированное название населенного пункта')
    is_active = models.BooleanField(default=True, verbose_name="Активно")

    class Meta:
        verbose_name = "Стоп-слово"
        verbose_name_plural = "Стоп-слова"
        ordering = ["word"]

    def __str__(self):
        return self.word
