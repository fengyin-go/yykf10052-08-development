"""加密机检修流转与签名通道接班的跨模块回归测试。"""

import pytest

from app.services import SERVICES
from app.store import store


@pytest.fixture()
def env(tmp_path, monkeypatch):
    # Store 路径在导入时固定；每个用例重建一个新库并热替换路径。
    db = tmp_path / "workbench.sqlite3"
    monkeypatch.setattr(store, "path", db)
    with store.connect() as conn:
        conn.execute("CREATE TABLE modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)")
    from app.seed import SEED_ROWS

    with store.connect() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO modules VALUES (?,?)",
            [
                (name, __import__("json").dumps(rows, ensure_ascii=False))
                for name, rows in SEED_ROWS.items()
            ],
        )
    return db


def _setup():
    hsm = SERVICES["hsm"]
    channel = SERVICES["channel"]
    m1, _ = hsm.create_entry({
        "设备编号": "M1", "运行状态": "运行中", "密钥槽数": "8", "负责人": "检修员"})
    q1, _ = channel.create_entry({
        "通道编号": "Q1", "通道类型": "签名通道", "当前负载": "0",
        "负责人": "运行员", "关联加密机": "M1"})
    return hsm, channel, m1, q1


def test_hsm_inspection_flow_and_single_release(env):
    hsm, channel, m1, q1 = _setup()

    entry, message = hsm.run_action(m1["id"], "停接")
    assert entry["检修状态"] == "停接待检修"
    assert entry["检修轮次"] == 1
    assert entry["abnormal"] is True

    # 越过检修直接恢复被拒绝
    blocked, message = hsm.run_action(m1["id"], "恢复")
    assert blocked is None
    assert "未通过验收不能恢复" in message

    # 未验收的读数不能让通道新增当班
    hsm.run_action(m1["id"], "登记读数", {"读数": "41"})
    q_entry, q_message = channel.run_action(q1["id"], "接班签认")
    assert q_entry["接班状态"] in ("待验收", "待重新核验")
    assert q_entry["当班班次"] == ""
    assert "不能新增当班通道" in q_message or "重新核验" in q_message

    # 验收完成后才能接班
    hsm.run_action(m1["id"], "验收通过", {"验收人": "验收员"})
    q_entry, q_message = channel.run_action(q1["id"], "接班签认")
    assert q_entry["接班状态"] == "已接班"
    assert q_entry["采用验收读数"] == "41"
    assert q_entry["当班班次"] == "Q1-M1-1"
    handovers = channel.pending_handovers("Q1")
    assert [row["验收读数"] for row in handovers] == ["41"]

    # 恢复两次只产生一次有效解除
    restored, message = hsm.run_action(m1["id"], "恢复")
    assert restored["有效解除"] == "REL-M1-1"
    again, message = hsm.run_action(m1["id"], "恢复")
    assert again["有效解除"] == "REL-M1-1"
    assert len(store.rows("hsm_releases")) == 1
    assert "不重复生效" in message


def test_shift_detail_keeps_accepted_reading(env):
    hsm, channel, m1, q1 = _setup()
    hsm.run_action(m1["id"], "停接")
    hsm.run_action(m1["id"], "登记读数", {"读数": "41"})
    hsm.run_action(m1["id"], "验收通过", {"验收人": "验收员"})
    channel.run_action(q1["id"], "接班签认")

    detail = channel.shift_detail("Q1")
    assert detail["采用检修轮次"] == 1
    assert detail["原验收读数"] == "41"
    assert detail["原验收依据"]["验收状态"] == "已验收"


def test_unverified_reading_not_used_by_sign_on(env):
    hsm, channel, m1, q1 = _setup()
    hsm.run_action(m1["id"], "停接")
    hsm.run_action(m1["id"], "登记读数", {"读数": "41"})
    hsm.run_action(m1["id"], "验收通过", {"验收人": "验收员"})

    # 检修员补报第二次异常读数，尚未验收
    hsm.run_action(m1["id"], "登记读数", {"读数": "78"})
    entry, message = channel.run_action(q1["id"], "接班签认")
    assert entry["接班状态"] in ("待重新核验", "已接班")
    if entry["接班状态"] == "已接班":
        # 若沿已受理验收接班，只能使用已验收的 41，绝不能用 78
        assert entry["采用验收读数"] == "41"
        assert entry["当班班次"] == "Q1-M1-1"
        assert "78" not in message
    else:
        assert "重新核验" in message
        assert entry["当班班次"] == ""

    # 未验收读数始终没有进入任何待审班次
    assert all(row["验收读数"] != "78" for row in store.rows("channel_handover"))


def test_new_round_after_restart_history(env):
    hsm, channel, m1, q1 = _setup()
    hsm.run_action(m1["id"], "停接")
    hsm.run_action(m1["id"], "登记读数", {"读数": "41"})
    hsm.run_action(m1["id"], "验收通过", {"验收人": "验收员"})
    channel.run_action(q1["id"], "接班签认")
    hsm.run_action(m1["id"], "恢复")

    # Q1 后续再次检修：旧班次的签认与读数仍可追查
    hsm.run_action(m1["id"], "停接")
    old = channel.shift_detail("Q1", "Q1-M1-1")
    assert old["原验收读数"] == "41"
    assert old["采用检修轮次"] == 1
