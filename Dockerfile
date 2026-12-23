# Используем официальный образ nginx
FROM nginx:1.26.0

# Обновляем пакеты и устанавливаем базовое ПО
RUN apt-get update && apt-get install -y \
    python3 \
    python3-pip \
    python3-venv \
    software-properties-common \
    curl \
    git \
    supervisor \
#    nginx \
    && rm -rf /var/lib/apt/lists/*

# Устанавливаем GDAL и зависимости
RUN apt-get update && apt-get install -y \
    gdal-bin \
    libgdal-dev \
    python3-gdal \
    libgeos-dev \
    libproj-dev \
    libspatialite-dev \
    spatialite-bin \
    nano \
    && rm -rf /var/lib/apt/lists/*

# Устанавливаем переменные окружения для GDAL
ENV GDAL_VERSION=3.4.3
ENV CPLUS_INCLUDE_PATH=/usr/include/gdal
ENV C_INCLUDE_PATH=/usr/include/gdal

COPY ./docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY ./docker/supervisord.conf /etc/supervisor/conf.d/supervisord.conf 

# Обновляем pip и устанавливаем Python зависимости
#RUN python3 -m pip install --upgrade pip setuptools wheel

# Устанавливаем рабочую директорию
ENV work_dir=/app
WORKDIR ${work_dir}
ADD . ${work_dir}
ADD docker ${work_dir}/docker

# Создаем виртуальную среду
RUN python3 -m venv /env

# Альтернативно, можно установить зависимости напрямую:
ENV PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10

RUN /env/bin/pip install \
    Django==5.2.* \
    gdal==$(gdal-config --version) \
    psycopg2-binary \
    Pillow \
    pymorphy3 \
	natasha \
#    numpy==1.26.4 \
\
    uwsgi \
    celery \
    flower \
    redis \
    packaging \
    zipp \
\
    django-solo \
    django_filter \
    dj-database-url \
    django-celery-beat \
    django-dynamic-raw-id \
    djangorestframework \
    djangorestframework-gis \
    django-bootstrap4 \
    django-crispy-forms \
    django-password-reset

RUN /env/bin/python3 manage.py collectstatic --noinput

EXPOSE 80

RUN mkdir /data

# set default locale for python
ENV LANG=C.UTF-8

CMD ["/app/docker/docker_start.sh"]
