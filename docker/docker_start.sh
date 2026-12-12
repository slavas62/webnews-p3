#!/bin/sh

set -e

/env/bin/python3 manage.py migrate --fake-initial --noinput
/usr/bin/supervisord
