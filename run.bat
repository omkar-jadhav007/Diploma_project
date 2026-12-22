@echo off
if not exist venv python -m venv venv
call venv\Scripts\activate
pip install -r requirements.txt
python manage.py makemigrations core
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
