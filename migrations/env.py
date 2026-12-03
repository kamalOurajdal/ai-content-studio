from alembic import context
from studio.db import engine
from studio.schema_v1 import metadata

with engine().connect() as conn:
    context.configure(connection=conn, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
