from sqlalchemy import text
from scripts.migrate_native_rest import migrate


async def test_additive_upgrade_retains_rows_and_second_apply_is_empty(memory):
    async with memory.engine.begin() as db:
        await db.exec_driver_sql('ALTER TABLE compat_automation_admissions DROP COLUMN created_at')
        await db.exec_driver_sql('ALTER TABLE native_automations DROP COLUMN connection_binding')
        await db.exec_driver_sql('ALTER TABLE native_telegram_inputs DROP COLUMN model')
        await db.exec_driver_sql('ALTER TABLE native_telegram_inputs DROP COLUMN reply_context')
        await db.exec_driver_sql('ALTER TABLE route_geometries DROP COLUMN extra_json')
        await db.exec_driver_sql('ALTER TABLE coord_project_tasks DROP COLUMN callsign')
    plan=await migrate(memory.engine)
    assert not plan['applied'] and len(plan['add_columns'])==6
    assert 'native_telegram_inputs.reply_context' in plan['add_columns']
    assert 'route_geometries.extra_json' in plan['add_columns']
    assert 'coord_project_tasks.callsign' in plan['add_columns']
    assert not plan['unsupported_columns']
    result=await migrate(memory.engine,apply=True)
    assert result['applied'] and not result['data_replacement']
    again=await migrate(memory.engine)
    assert not again['new_tables'] and not again['add_columns']
    async with memory.engine.connect() as db:
        assert await db.scalar(text('SELECT count(*) FROM users'))==2
