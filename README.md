# Leave Management System (Django + PostgreSQL)

A minimal, role-based Leave Management System built with Django and PostgreSQL.

## Roles
- **ADMIN**: manage users; manage configs (companies, departments, leave types)
- **APPROVER**: can apply for leave and approve others' requests
- **USER**: can apply for leave

## Quick Start

1. **Create and configure PostgreSQL database**
   - Option A: run the provided script (edit passwords first):

     ```sql
     -- psql -U postgres -f init_db.sql
     ```

   - Option B: manually:
     ```sql
     CREATE ROLE leave_user LOGIN PASSWORD 'changeme';
     CREATE DATABASE leave_mgmt OWNER leave_user;
     GRANT ALL PRIVILEGES ON DATABASE leave_mgmt TO leave_user;
     ```

2. **Set up Python env**
   ```bash
   cd leave_mgmt
   python -m venv .venv
   . .venv/Scripts/activate  # Windows
   # or: source .venv/bin/activate  # macOS/Linux
   pip install -r requirements.txt
   cp .env.example .env
   ```

3. **Run migrations & create superuser**
   ```bash
   python manage.py makemigrations
   python manage.py migrate
   python manage.py createsuperuser  # use an email you control
   ```

4. **Start the server**
   ```bash
   python manage.py runserver
   ```

5. **Login**
   - Go to: http://127.0.0.1:8000/
   - Use your email + password (email-based login enabled)

## Notes
- The project uses a **custom user model** extending `AbstractUser` with `role`, `company`, and `department` fields. Email is unique and login is via email.
- Admin UI for quick inspection: `/admin` (Django admin).
- App pages:
  - `/dashboard` — personalized dashboard
  - `/leave/apply` — apply for leave
  - `/leave/my` — my leave requests
  - `/approve/pending` — approver's queue
  - `/admin/users` — (app) create users (ADMIN only)
  - `/config/*` — manage companies, departments, leave types (ADMIN only)

## Environment variables
See `.env.example`. The app reads `.env` via `python-dotenv` at startup.

## Security
- Passwords are securely hashed by Django's built-in auth system.
- CSRF protection is enabled on all forms.
