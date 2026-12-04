"""Provision the optional published operator capability on a disposable projection schema."""

from importlib.resources import files

from sqlalchemy import text


async def application_role(database):
    async with database.store.engine.connect() as app:
        return await app.scalar(text("SELECT quote_ident(current_user)"))


async def install_statistics(database):
    script = files("eaief.adapters.storage.postgres").joinpath("projection_statistics.sql")
    role = await application_role(database)
    async with database.admin.begin() as owner:
        await owner.exec_driver_sql(script.read_text(encoding="utf-8"))
        await owner.exec_driver_sql(
            f"GRANT EXECUTE ON FUNCTION eaief_refresh_index_statistics() TO {role}"
        )
