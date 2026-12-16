"""Tests de l'instantané du jour envoyé à brainbot (sans données clientes)."""

import app as nails


def test_snapshot_forme():
    snap = nails._today_snapshot()
    assert isinstance(snap, dict)
    if snap:
        assert "appointments_today" in snap
        assert "ca_today_eur" in snap
        assert "ca_month_eur" in snap
        nxt = snap["next_appointment"]
        if nxt is not None:
            assert set(nxt) == {"date", "start", "service"}
            # Aucune donnée cliente dans l'instantané.
            assert "client" not in nxt and "notes" not in nxt
