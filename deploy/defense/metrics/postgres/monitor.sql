-- Права axis_metrics. Роль создаёт post_init.sh, пароль читается из файла и сюда не пишется.
-- pg_monitor не включает pg_read_all_data и не даёт SELECT на таблицы.
GRANT pg_monitor TO axis_metrics;
GRANT CONNECT ON DATABASE axis TO axis_metrics;
