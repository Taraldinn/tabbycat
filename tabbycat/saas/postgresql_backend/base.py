from django.db.backends.postgresql.base import DatabaseWrapper as PostgresDatabaseWrapper

from saas.schema import apply_search_path, get_current_schema


class DatabaseWrapper(PostgresDatabaseWrapper):
    """PostgreSQL backend that automatically keeps search_path synchronized
    with the active tenant schema from saas.schema.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saas_schema = None

    def get_new_connection(self, conn_params):
        self._saas_schema = None
        return super().get_new_connection(conn_params)

    def close(self):
        self._saas_schema = None
        return super().close()

    def _rollback(self):
        self._saas_schema = None
        return super()._rollback()

    def _set_autocommit(self, autocommit):
        self._saas_schema = None
        return super()._set_autocommit(autocommit)

    def create_cursor(self, name=None):
        cursor = super().create_cursor(name=name)
        target_schema = get_current_schema()
        if self._saas_schema != target_schema:
            self._saas_schema = target_schema
            try:
                if name is not None:
                    with super().create_cursor() as init_cursor:
                        apply_search_path(init_cursor, target_schema)
                else:
                    apply_search_path(cursor, target_schema)
            except Exception:
                self._saas_schema = None
                raise
        return cursor
