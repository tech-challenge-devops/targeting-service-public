"""Conexão com o PostgreSQL (RDS) usando token IAM em vez de senha.

Com DB_IAM_AUTH=true o pool gera um token do RDS (vale 15 minutos, só para abrir a conexão)
a cada nova conexão e usa sslmode=require. Conexões com mais de MAX_CONN_AGE segundos são
descartadas ao serem retiradas do pool, então nenhuma fica velha demais.
Credenciais vêm da role do pod (IRSA), pela cadeia padrão do boto3.
"""
import os
import time

import psycopg2
from psycopg2.pool import SimpleConnectionPool

MAX_CONN_AGE = 600  # 10 minutos, abaixo dos 15 do token


def iam_auth_enabled():
    return os.getenv("DB_IAM_AUTH", "").lower() == "true"


def iam_settings_from_env():
    """Lê DB_HOST, DB_PORT, DB_NAME, DB_USER e AWS_REGION; erro se faltar algum."""
    region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    values = {
        "host": os.getenv("DB_HOST"),
        "port": int(os.getenv("DB_PORT") or 5432),
        "dbname": os.getenv("DB_NAME"),
        "user": os.getenv("DB_USER"),
        "region": region,
    }
    missing = [k for k in ("host", "dbname", "user", "region") if not values[k]]
    if missing:
        raise ValueError("DB_IAM_AUTH=true exige DB_HOST, DB_NAME, DB_USER e AWS_REGION (faltando: %s)" % ", ".join(missing))
    return values


def generate_token(settings, client=None):
    if client is None:
        import boto3

        client = boto3.client("rds", region_name=settings["region"])
    return client.generate_db_auth_token(
        DBHostname=settings["host"], Port=settings["port"], DBUsername=settings["user"], Region=settings["region"]
    )


class IamConnectionPool(SimpleConnectionPool):
    """SimpleConnectionPool que gera um token IAM novo a cada conexão e recicla as antigas."""

    def __init__(self, minconn, maxconn, settings, token_client=None, max_age=MAX_CONN_AGE, clock=time.monotonic):
        self._settings = settings
        self._token_client = token_client
        self._max_age = max_age
        self._clock = clock
        self._born = {}
        super().__init__(minconn, maxconn)

    def _connect(self, key=None):
        s = self._settings
        conn = psycopg2.connect(
            host=s["host"],
            port=s["port"],
            dbname=s["dbname"],
            user=s["user"],
            password=generate_token(s, self._token_client),
            sslmode="require",
        )
        self._born[id(conn)] = self._clock()
        if key is not None:
            self._used[key] = conn
            self._rused[id(conn)] = key
        else:
            self._pool.append(conn)
        return conn

    def getconn(self, key=None):
        conn = super().getconn(key)
        born = self._born.get(id(conn))
        if born is not None and self._clock() - born > self._max_age:
            # Velha: fecha e troca por uma conexão nova (com token novo).
            self.putconn(conn, key, close=True)
            self._born.pop(id(conn), None)
            conn = super().getconn(key)
        return conn


def create_pool(minconn, maxconn, database_url=None, token_client=None):
    """Pool por token IAM se DB_IAM_AUTH=true; senão o pool tradicional por DATABASE_URL."""
    if iam_auth_enabled():
        return IamConnectionPool(minconn, maxconn, iam_settings_from_env(), token_client)
    return SimpleConnectionPool(minconn, maxconn, dsn=database_url)
