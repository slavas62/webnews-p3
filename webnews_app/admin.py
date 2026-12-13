# -*- coding: utf-8 -*-
from __future__ import unicode_literals

from django.contrib.gis import admin
from .models import*

# Register your models here.
@admin.register(Alerts)
class Alerts(admin.GISModelAdmin):
    display_wkt = True
    list_filter = ['type',]
    search_fields = ['title']
    list_display = ['type', 'title', 'date_pub',] # 'url']
    
    def get_form(self, request, obj=None, **kwargs): # стилизация полей формы в админке
        form = super(Alerts, self).get_form(request, obj, **kwargs)
#        form.base_fields['url'].widget.attrs['style'] = 'width: 47em;'
        return form

@admin.register(AlertsType)
class AlertsType(admin.GISModelAdmin):
    list_filter = ['name']
    search_fields = ['name']
    list_display = ['name','url']
    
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
    list_display = ("word", "is_active")
    list_editable = ("is_active",)
    search_fields = ("word",)
    list_filter = ("is_active",)
