# Образ web: фронт собирает node, отдаёт nginx образа от его пользователя nginx (uid 101).
# Контекст — корень репозитория, белый список — Dockerfile.dockerignore рядом (нужен BuildKit).
# Базы — тег линии и дайджест: последний патч линии старше 14 суток от выхода версии
# (decisions Ч1.5б, срез 0). nginx 1.30.7 — исключение по слову владельца 2026-11-23T12:05Z:
# выпуск закрывает находки скана образа (A126). node — только стадия сборки, в итог не попадает.

# Сборка: пакеты только по замку; битая сборка или оракул сборки роняют сборку образа.
FROM node:24-alpine@sha256:a34ab6d7f6f4813f4d0c5469d74685604b962fbdbf5793a7bc7b4998ecb867c8 AS build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci
COPY frontend/ ./
RUN npm run build
RUN npm run check:dist

# Итог: в корне сайта — ровно dist/, в conf.d — только наш файл; pid и временные файлы — в /tmp:
# корень контейнера только для чтения. Правка pid проверяется: другой вид строки роняет сборку.
# Динамические модули образа сняты без сети: ни один не грузится, а с ними уходят libxml2 и
# libxslt — находки скана. Модуль, которого нет в списке, роняет сборку проверкой каталога.
# OpenSSL — из сети, пока в базе нет исправления CVE-2026-124709 (decisions 6в-2а 2026-12-01):
# не ниже 3.5.9-r2, иначе сборка падает; берётся любая новее. Исключение из 14 суток — словом
# владельца 2026-12-01T14:21:17Z, до запроса поддержки 2026-12-15 — словом 2026-12-02T08:43Z.
FROM nginx:1.30-alpine@sha256:caf4e1e032a20f9c3c5e28fc7f25ffd768ad8677b4975c54193075997b3a97e3 AS web
RUN apk upgrade --no-cache libssl3 libcrypto3 \
    && for p in libssl3 libcrypto3; do \
        v=$(apk list -I "$p" | sed -n "s/^$p-\([^ ]*\) .*/\1/p"); \
        case "$(apk version -t "$v" 3.5.9-r2)" in \
            "="|">") ;; *) echo "$p $v < 3.5.9-r2"; exit 1;; esac; \
    done \
    && apk del --no-network nginx-module-acme nginx-module-geoip nginx-module-image-filter \
        nginx-module-njs nginx-module-xslt \
    && [ -z "$(ls -A /usr/lib/nginx/modules 2>/dev/null)" ] \
    && sed -i -e '/^user /d' -e 's,^pid .*,pid /tmp/nginx.pid;,' /etc/nginx/nginx.conf \
    && grep -qx 'pid /tmp/nginx.pid;' /etc/nginx/nginx.conf \
    && rm -rf /usr/share/nginx/html/* /etc/nginx/conf.d/*
COPY deploy/web/nginx.conf /etc/nginx/conf.d/web.conf
COPY deploy/web/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=build /build/dist/ /usr/share/nginx/html/
USER 101
EXPOSE 8080
