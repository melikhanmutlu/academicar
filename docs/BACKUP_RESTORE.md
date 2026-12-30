# Restoring from a backup archive

Each `academic_ar_backup_<date>.zip` (Railway volume `backups/`, offsite copy in
the B2 bucket under `admin_backups/`) holds:

- `database/postgres_dump.sql`: plain SQL from `pg_dump --no-owner --no-privileges`
- `uploads/`, `converted/`, `qr_codes/`, `pdfs/`, `blog_images/`, `institution_logos/`
- `manifest.txt` (file counts per folder) and `qr_links.tsv`

Not in the archive: Railway environment variables and secrets (keep them in a
password manager), and medical scans (deleted after conversion by design).

## Steps

1. Create an **empty** PostgreSQL 18 database. Do not start the app against it
   first: `db.create_all()` would create the tables and the dump would then fail
   with "relation already exists".
2. Load the dump:
   `psql -v ON_ERROR_STOP=1 "$DATABASE_URL" < database/postgres_dump.sql`
3. Copy the six folders from the zip into the new storage root (the Railway
   volume mount, `STORAGE_ROOT`), keeping their names.
4. Set the environment variables (from the password manager), with
   `DATABASE_URL` pointing at the restored database, and start the app.
5. Check `/health`, sign in, open a project page, a viewer and a blog post.

Tested on 2026-12-30 with Postgres 18 (backup, restore into an empty database
and folder, then the checks in step 5 all passed).
