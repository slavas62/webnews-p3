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

from natasha import (
    Segmenter,
    MorphVocab,
    NewsEmbedding,
    NewsMorphTagger,
    NewsNERTagger,
    Doc,
)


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

    TYPE_PRIORITY = {
        'locality': 1,
        'place': 2,
        'district': 3,
        'region': 4,
        'country': 5,
    }

    def __init__(self):
        super().__init__()
        self.logger = logging.getLogger(self.LOGGER_NAME)
        self.logger.setLevel(logging.INFO)
        self.morph = pymorphy3.MorphAnalyzer()
        self.segmenter = Segmenter()
        self.morph_vocab = MorphVocab()
        emb = NewsEmbedding()
        self.morph_tagger = NewsMorphTagger(emb)
        self.ner_tagger = NewsNERTagger(emb)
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
        Приводит название (одно слово, словосочетание или название через дефис)
        к начальной форме с приоритетом тега топонима (Geox) и единственного числа.
        """
        if not name:
            return ''

        if not hasattr(self, "morph"):
            self.morph = pymorphy3.MorphAnalyzer()

        minor_words = {'на', 'в', 'во', 'и', 'у', 'по', 'над', 'под', 'при', 'о', 'об', 'с', 'со', 'за', 'из'}

        def normalize_single_token(token: str) -> str:
            parses = self.morph.parse(token)
            geox_parse = next((p for p in parses if 'Geox' in p.tag), None)
            if geox_parse and geox_parse.normal_form:
                return geox_parse.normal_form
            sing_parse = next((p for p in parses if 'sing' in p.tag), None)
            if sing_parse and sing_parse.normal_form:
                return sing_parse.normal_form
            return parses[0].normal_form

        words = name.split()
        normal_words = []

        for word in words:
            if '-' in word:
                parts = word.split('-')
                if any(p.lower() in minor_words for p in parts[1:]):
                    first_norm = normalize_single_token(parts[0])
                    rest = '-'.join(p.lower() for p in parts[1:])
                    normal_words.append(f"{first_norm}-{rest}")
                else:
                    normal_words.append(normalize_single_token(word))
            else:
                normal_words.append(normalize_single_token(word))

        return ' '.join(normal_words)

    def get_url_geocode(self):
        for rec in AlertsGeocode.objects.all():
            if rec.active:
                return rec
        return None

    def is_valid_toponym(self, word: str) -> bool:
        """
        Проверяет, подходит ли слово на роль топонима в запасном пословном проходе.
        """
        if len(word) <= 2 or not word[0].isupper() or word.isupper():
            return False
        if re.search(r'[a-zA-Z\d]', word):
            return False

        parses = self.morph.parse(word)

        if any('Geox' in p.tag for p in parses):
            return True

        primary_tag = parses[0].tag
        if any(tag in primary_tag for tag in ('Name', 'Surn', 'Patr')):
            return False

        return True

    def normalize_geo_phrase(self, toponym_raw: str, type_raw: str) -> str:
        """
        Приводит топоним и тип объекта к естественному виду в именительном падеже.
        """
        type_parsed = self.morph.parse(type_raw)[0]
        type_nom = type_parsed.inflect({'nomn'})
        type_result = type_nom.word if type_nom else self.word_end_correct(type_raw)

        parses = self.morph.parse(toponym_raw)
        toponym_parsed = next((p for p in parses if 'Geox' in p.tag), parses[0])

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
        Приводит топоним к аккуратному регистру с учётом предлогов и слов-типов.
        """
        if not text:
            return ''

        minor_words = {'на', 'в', 'во', 'и', 'у', 'по', 'над', 'под', 'при', 'о', 'об', 'с', 'со', 'за', 'из'}
        geo_types = {
            'округ', 'область', 'район', 'край', 'республика', 'остров', 'острова', 'штат', 'провинция',
            'город', 'село', 'деревня', 'посёлок', 'поселок', 'станица', 'хутор', 'пгт', 'ГЭС'
        }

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

    def extract_locations(self, text: str) -> list:
        """
        Извлекает географические сущности (LOC) через natasha и возвращает
        пары (нормализованная_форма, исходная_форма_в_тексте).
        """
        if not text:
            return []

        clean_text = html.unescape(text)
        clean_text = re.sub(r'<[^>]+>', ' ', clean_text)
        clean_text = re.sub(r'\s+', ' ', clean_text).strip()

        doc = Doc(clean_text)
        doc.segment(self.segmenter)
        doc.tag_morph(self.morph_tagger)
        doc.tag_ner(self.ner_tagger)

        locations = []
        seen = set()

        for span in doc.spans:
            if span.type != 'LOC':
                continue
            span.normalize(self.morph_vocab)
            raw_loc = (span.text or '').strip()
            norm_loc = (span.normal or raw_loc).strip()
            key = (norm_loc.lower(), raw_loc.lower())
            if norm_loc and key not in seen:
                seen.add(key)
                locations.append((norm_loc, raw_loc))

        return locations

    def extract_fallback_candidates(self, text: str) -> list:
        """
        Запасной пословный сбор кандидатов (если natasha не выделила ни одной LOC).
        """
        clean_text = html.unescape(text)
        clean_text = re.sub(r'<[^>]+>', '', clean_text)
        clean_text = re.sub(r'[\/,:;#%@*«»"\']+', '', clean_text)

        sentences = re.split(r'[.!?]+', clean_text)
        geo_types = {
            'округ', 'область', 'район', 'край', 'республика', 'остров', 'острова', 'штат', 'провинция',
            'город', 'село', 'деревня', 'посёлок', 'поселок', 'станица', 'хутор', 'пгт', 'ГЭС'
        }
        candidates = []

        for sentence in sentences:
            words = sentence.strip().split()
            if len(words) <= 1:
                continue

            skip_count = 0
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

                candidates.append((candidate, word))

        return candidates

    def is_exact_mapbox_match(self, feature: dict, candidate: str, raw_word: str) -> bool:
        """
        Проверяет ответ Mapbox Geocoding API v6:
        1) feature_type входит в ('country', 'region', 'district', 'place', 'locality').
        2) Название объекта полностью совпадает с кандидатом или исходной формой.
        """
        props = feature.get('properties', {})
        feature_type = props.get('feature_type', '')

        if feature_type not in self.TYPE_PRIORITY:
            return False

        names = [
            props.get('name', ''),
            props.get('name_preferred', ''),
        ]

        markers_re = (
            r'\b(город|село|деревня|поселок|посёлок|станица|хутор|пгт|'
            r'область|край|республика|округ|автономный|район|провинция|остров)\b'
        )

        def normalize_str(s: str, strip_markers: bool = False) -> str:
            s = s.lower().replace('ё', 'е')
            if strip_markers:
                s = re.sub(markers_re, '', s)
            return re.sub(r'\s+', ' ', s).strip()

        cand_full = normalize_str(candidate, strip_markers=False)
        cand_stripped = normalize_str(candidate, strip_markers=True)

        raw_full = normalize_str(raw_word, strip_markers=False)
        raw_stripped = normalize_str(raw_word, strip_markers=True)

        for n in names:
            if not n:
                continue

            found_full = normalize_str(n, strip_markers=False)

            if feature_type in ('country', 'place', 'locality'):
                if found_full in (cand_stripped, raw_stripped) and found_full != '':
                    return True

            elif feature_type in ('region', 'district'):
                found_stripped = normalize_str(n, strip_markers=True)
                if found_full in (cand_full, raw_full):
                    return True
                if found_stripped and found_stripped in (cand_stripped, raw_stripped):
                    return True

        return False

    def request_mapbox(self, base_url: str, par_name: str, query_text: str):
        """Выполняет запрос к Mapbox API v6 и возвращает (data, urlword)."""
        urlword = base_url + urllib.parse.urlencode({par_name: query_text.encode('utf-8')})

        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE

            req = urllib.request.Request(
                urlword,
                headers={
                    "User-Agent": "webnews_app/2.0 (slavas62@gmail.com)",
                    "Connection": "close",
                },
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
                return json.loads(resp), urlword
            print(f"Не удалось получить ответ от сервера для {urlword}")
        except urllib.error.HTTPError as err:
            self.logger.error(u'Ошибка геокодирования новости %s' % (err.code))

        return {}, urlword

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

        if key:
            url = url + key + '=' + api + '&'

        # 1. Основной поиск через natasha (LOC), запасной — пословный проход
        candidate_pairs = self.extract_locations(title)
        if not candidate_pairs:
            candidate_pairs = self.extract_fallback_candidates(title)

        best_rank = 999
        best_result = None

        for candidate, raw_word in candidate_pairs:
            norm_check = self.word_end_correct(candidate)
            if norm_check in self.stop_words_map:
                continue

            # Проверяем нормальную форму; если не дала совпадения и исходная отличается (например, на '-о'), пробуем её
            queries = [candidate]
            alt_lemma = self.word_end_correct(raw_word)
            if alt_lemma and alt_lemma.lower() != candidate.lower():
                queries.append(alt_lemma)

            for q in queries:
                data, urlword = self.request_mapbox(url, par, q)
                features = data.get('features', []) if isinstance(data, dict) else []
                matched_for_q = False

                for feat in features:
                    if not self.is_exact_mapbox_match(feat, q, raw_word):
                        continue
                    coords = feat.get('geometry', {}).get('coordinates', [])
                    if len(coords) < 2:
                        continue

                    ftype = feat.get('properties', {}).get('feature_type', '')
                    rank = self.TYPE_PRIORITY.get(ftype, 999)
                    if rank < best_rank:
                        official_name = feat.get('properties', {}).get('name') or q
                        best_rank = rank
                        best_result = (
                            f'POINT({coords[0]} {coords[1]})',
                            self.format_toponym_case(official_name),
                            urlword,
                        )
                    matched_for_q = True
                    break

                if matched_for_q:
                    break

            # Если уже найден самый точный тип (locality), дальше не запрашиваем
            if best_rank == 1:
                break

        if best_result:
            point, search, geocode_url = best_result
            print(GEOSGeometry(point))

        return GEOSGeometry(point), search, geocode_url

    def fallback_from_stopwords(self, *texts):
        """
        Запасной поиск: если реальный топоним не найден (был бы 'По умолчанию'),
        ищет в текстах стоп-слово с указанным городом (city) в модели StopWord
        и возвращает (GEOSGeometry, search, geocode_url).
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

                if i + 1 < len(words):
                    two_words = f"{norm_word} {self.word_end_correct(words[i + 1])}"
                    if two_words in self.stop_words_map and self.stop_words_map[two_words]:
                        replacement_city = self.stop_words_map[two_words]
                        break

                if norm_word in self.stop_words_map and self.stop_words_map[norm_word]:
                    replacement_city = self.stop_words_map[norm_word]
                    break

            if replacement_city:
                break

        if not replacement_city:
            return default_point, '', ''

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

        urlsou = newstr[beg:end]

        default_point = GEOSGeometry('POINT(37.6 55.7)')
        raw_autor = child[6].text if len(child) > 6 and child[6].text else ''
        raw_title = html.unescape(child[1].text or '')
        raw_content = html.unescape(child[5].text if len(child) > 5 and child[5].text else '')

        geocod, search, geocode_url = self.coords_from_title(raw_title)
        if raw_content and not search:
            geocod, search, geocode_url = self.coords_from_title(raw_content)

        if not search:
            geocod, search, geocode_url = self.fallback_from_stopwords(raw_title, raw_content)

        if not search:
            search = 'По умолчанию'
            geocod = default_point
            geocode_url = ''

        full_title = f'[{search}] - {raw_title}'

        data = {
            'tagid': child[0].text,
            'title': full_title,
            'url': urlsou,
            'url_search': geocode_url,
            'date_pub': child[3].text,
            'date_upd': timezone.now(),
            'content': raw_content,
            'autor': raw_autor,
            'type_name': name,
            'type_id': newsid,
            'geom': geocod,
        }

        try:
            news_exist = Alerts.objects.get(tagid=data['tagid'])
            if news_exist:
                return news_exist, True
        except Alerts.DoesNotExist:
            pass

        print('%s' % (full_title))
        print('%s' % (geocode_url))
        return Alerts.objects.get_or_create(**data)

