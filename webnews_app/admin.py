# -*- coding: utf-8 -*-
from __future__ import unicode_literals

from django.contrib.gis import admin
from .models import*

from django.contrib.gis.forms.widgets import OpenLayersWidget

from django.utils.safestring import mark_safe

class GoogleMapWidget(OpenLayersWidget):
    template_name = 'gis/google_yandex.html'

# Register your models here.
@admin.register(Alerts)
class Alerts(admin.GISModelAdmin):
    display_wkt = True
    list_filter = ['type',]
#    search_fields = ['title']
#    list_display = ['type', 'title', 'date_pub', 'date_upd'] # 'url']

    gis_widget = GoogleMapWidget
    gis_widget_kwargs = {
        'attrs': {
            'default_lon': 37.6173,  # Москва (долгота)
            'default_lat': 55.7558,  # Москва (широта)
            'default_zoom': 10,
        },
    }

    # 1. Отображение HTML в общем списке новостей (таблице)
    list_display = ('type', 'html_title', 'date_pub', 'date_upd')

    @admin.display(description='Заголовок')
    def html_title(self, obj):
        return mark_safe(obj.title) if obj.title else ''

    # 2. Скрываем стандартные окна ввода с сырыми тегами внутри карточки
    exclude = ('title', 'content')

    # 3. Отображение отрендеренного HTML рядом с полями внутри карточки редактирования
    readonly_fields = ('preview_title', 'preview_content')

    @admin.display(description='Заголовок')
    def preview_title(self, obj):
        return mark_safe(obj.title) if obj.title else ''

    @admin.display(description='Краткое описание')
    def preview_content(self, obj):
        return mark_safe(obj.content) if obj.content else ''
    
    def get_form(self, request, obj=None, **kwargs): # стилизация полей формы в админке
        form = super(Alerts, self).get_form(request, obj, **kwargs)
#        form.base_fields['url'].widget.attrs['style'] = 'width: 47em;'
        return form

@admin.register(AlertsType)
class AlertsType(admin.GISModelAdmin):
    list_filter = ['name']
    search_fields = ['name']
    list_display = ['name', 'url', 'active']
    
    def get_form(self, request, obj=None, **kwargs): # стилизация полей формы в админке
        form = super(AlertsType, self).get_form(request, obj, **kwargs)
        form.base_fields['url'].widget.attrs['style'] = 'width: 47em;'
        return form
    
@admin.register(AlertsGeocode)
class AlertsGeocode(admin.GISModelAdmin):
    display_wkt = True
    list_filter = ['name',]
    search_fields = ['name']
    list_display = ['name', 'key_name', 'par_name', 'url', 'active']
    
    def get_form(self, request, obj=None, **kwargs): # стилизация полей формы в админке
        form = super(AlertsGeocode, self).get_form(request, obj, **kwargs)
        form.base_fields['url'].widget.attrs['style'] = 'width: 47em;'
        return form

@admin.register(StopWord)
class StopWordAdmin(admin.ModelAdmin):
    list_display = ("word", "city", "is_active",)
    list_editable = ("is_active",)
    search_fields = ("word", "city",)
    list_filter = ("is_active",)
