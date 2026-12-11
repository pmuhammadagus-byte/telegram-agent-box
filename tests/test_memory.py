from tgagent import memory


def test_add_list_dedupe_and_owner_only_delete():
    i, created = memory.add(1, "  Suka jawaban   singkat ")
    assert created
    assert memory.add(1, "suka jawaban singkat") == (i, False)
    memory.add(2, "fakta user lain")
    assert memory.items(1) == [(i, "Suka jawaban singkat")]
    assert not memory.delete(2, i)  # other user cannot delete it
    assert memory.delete(1, i)
    assert memory.items(1) == []


def test_empty_fact_rejected():
    import pytest

    with pytest.raises(ValueError):
        memory.add(1, "   ")


def test_render_keeps_newest_within_budget():
    for n in range(10):
        memory.add(1, f"fakta nomor {n} " + "x" * 50)
    out = memory.render(1, budget=200)
    assert "fakta nomor 9" in out
    assert "fakta nomor 0" not in out
    assert out.index("nomor 8") < out.index("nomor 9")  # oldest-first order
