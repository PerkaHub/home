from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from domprozrachno.config import get_settings

url = str(get_settings().database_url).replace("postgresql://", "postgresql+psycopg://", 1)
if context.is_offline_mode():
    context.configure(url=url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(url, poolclass=NullPool).connect() as connection:
        context.configure(connection=connection, transactional_ddl=True)
        with context.begin_transaction():
            context.run_migrations()
