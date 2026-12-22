#!/usr/bin/env bash
[ -d venv ] || python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python manage.py makemigrations core
python manage.py migrate        # creates db.sqlite3 + default admin + waste prices
python manage.py runserver 127.0.0.1:8000
