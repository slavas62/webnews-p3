# -*- coding: utf-8 -*-

import logging
from celery import shared_task
from .loader import AlertsDBLoader
from .models import AlertsType

logger = logging.getLogger('update.main_updater')

@shared_task
def alerts_update_task():
    print('*******************************************************************')
    print('********* Задача - webnews_app.tasks.alerts_update_task ***********')
    print('*******************************************************************')
    
    try:
#        for type in AlertsType.objects.all():
#            print(type.id, type.name, type.url)
#            return AlertsDBLoader().update(type.id, type.name, type.url)
        return AlertsDBLoader().update()
    
    except Exception as e:
        logger.error('%s updater error: %s' % (AlertsDBLoader, e))

