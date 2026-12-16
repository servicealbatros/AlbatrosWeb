import sqlite3

from scheduler import init_scheduler_db, list_yard_orders


def test_yard_orders_stay_oldest_first_across_statuses_and_refreshes(tmp_path):
    db = tmp_path / 'yard.db'
    init_scheduler_db(db)
    with sqlite3.connect(db) as conn:
        conn.executemany('''INSERT INTO dashboard_yard_orders
            (source_key,job_number,registration,status,opened_at,created_at)
            VALUES (?,?,?,?,?,?)''', [
            ('new', 'PHDEV-3', 'AA01NEW', 'in_curte', '2026-12-16T08:00:00', '2026-12-16 08:00:00'),
            ('old', 'PHDEV-1', 'ZZ99OLD', 'in_ofertare', '2026-11-20 08:00:00', '2026-12-16 08:00:00'),
            ('fallback', 'PHDEV-2', 'BB02MID', 'in_curte', '', '2026-12-01 08:00:00'),
            ('closed', 'PHDEV-0', 'CC03OUT', 'inchis_dsm', '2026-01-01', '2026-01-01'),
        ])
    expected = ['old', 'fallback', 'new']
    assert [r['source_key'] for r in list_yard_orders(db)] == expected
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE dashboard_yard_orders SET status='in_ofertare',updated_at=CURRENT_TIMESTAMP WHERE source_key='new'")
    assert [r['source_key'] for r in list_yard_orders(db)] == expected
