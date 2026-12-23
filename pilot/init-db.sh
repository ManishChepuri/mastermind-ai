# Sourced by the Supabase Postgres image on initialization of a NEW volume.
(
  set -eu
  psql -v ON_ERROR_STOP=1 --username supabase_admin --dbname postgres <<'SQL'
\getenv auth_password PILOT_AUTH_PASSWORD
\getenv rest_password PILOT_REST_PASSWORD
alter role supabase_auth_admin password :'auth_password';
alter role authenticator password :'rest_password';
SQL
  for migration in /mastermind-migrations/*.sql; do
    psql -v ON_ERROR_STOP=1 --single-transaction --username postgres --dbname postgres --file "$migration"
  done
)
