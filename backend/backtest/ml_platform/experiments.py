# -*- coding: utf-8 -*-
"""实验注册库（experiments.db）—— 平台地基。

三张表：
  experiments  每次实验一行：模型、品种、数据文件哈希、口径配置、git commit
  results      每折一行：训练/验证样本数、阈值、样本外指标
  decisions    晋级状态机：candidate → wf_pass → shadow → ab → adopted / rejected

设计原则：实验与口径强绑定 —— 数据文件 SHA、口径配置 JSON、git commit 缺一不可。
上次「语义修正后全部数字作废」的根因就是实验与口径脱钩，这里从结构上堵死。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "experiments.db")

# 晋级状态机（与 adopt/shadow 链条对齐）
ST_CANDIDATE = "candidate"    # 刚跑完，待判
ST_WF_PASS = "wf_pass"        # 通过 purged walk-forward
ST_WF_FAIL = "wf_fail"        # 样本外无增量，归档
ST_SHADOW = "shadow"          # 影子验证中
ST_AB = "ab"                  # A/B 灰度中
ST_ADOPTED = "adopted"        # 已合入主线
ST_REJECTED = "rejected"      # 影子/A/B 阶段被否


def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS experiments (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at    TEXT NOT NULL,
            model         TEXT NOT NULL,
            symbol        TEXT NOT NULL,
            tf            TEXT NOT NULL,
            data_file     TEXT NOT NULL,
            data_sha      TEXT NOT NULL,
            git_commit    TEXT NOT NULL,
            st_periods    INTEGER,
            st_multiplier REAL,
            label_cfg     TEXT NOT NULL,      -- 出场口径 JSON（标签由此产生）
            feature_set   TEXT NOT NULL,      -- 特征集名/版本
            n_samples     INTEGER,
            n_win         INTEGER,
            status        TEXT NOT NULL DEFAULT 'candidate'
        );
        CREATE TABLE IF NOT EXISTS results (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            exp_id    INTEGER NOT NULL REFERENCES experiments(id),
            fold      INTEGER NOT NULL,       -- -1 = 汇总行
            n_train   INTEGER, n_valid INTEGER,
            threshold REAL,
            metrics   TEXT NOT NULL           -- 该折指标 JSON
        );
        CREATE TABLE IF NOT EXISTS decisions (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            exp_id  INTEGER NOT NULL REFERENCES experiments(id),
            state   TEXT NOT NULL,
            note    TEXT,
            at      TEXT NOT NULL
        );
        """
    )
    return con


def git_commit() -> str:
    try:
        root = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=root,
            capture_output=True, text=True, timeout=10)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return "unknown"


def file_sha(path: str, n: int = 16) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def register_experiment(*, model: str, symbol: str, tf: str, data_file: str,
                        st_periods: int, st_multiplier: float,
                        label_cfg: dict, feature_set: str,
                        n_samples: int, n_win: int) -> int:
    con = _connect()
    sha = file_sha(data_file) if os.path.isfile(data_file) else data_file
    cur = con.execute(
        "INSERT INTO experiments (created_at, model, symbol, tf, data_file,"
        " data_sha, git_commit, st_periods, st_multiplier, label_cfg,"
        " feature_set, n_samples, n_win, status)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'candidate')",
        (time.strftime("%Y-%m-%d %H:%M:%S"), model, symbol, tf,
         os.path.basename(data_file) if os.path.isfile(data_file) else data_file,
         sha, git_commit(),
         st_periods, st_multiplier, json.dumps(label_cfg, ensure_ascii=False),
         feature_set, n_samples, n_win))
    con.commit()
    exp_id = cur.lastrowid
    con.close()
    return exp_id


def add_result(exp_id: int, fold: int, n_train: int, n_valid: int,
               threshold: float | None, metrics: dict) -> None:
    con = _connect()
    con.execute(
        "INSERT INTO results (exp_id, fold, n_train, n_valid, threshold, metrics)"
        " VALUES (?,?,?,?,?,?)",
        (exp_id, fold, n_train, n_valid, threshold,
         json.dumps(metrics, ensure_ascii=False)))
    con.commit()
    con.close()


def set_decision(exp_id: int, state: str, note: str = "") -> None:
    con = _connect()
    con.execute("UPDATE experiments SET status=? WHERE id=?", (state, exp_id))
    con.execute(
        "INSERT INTO decisions (exp_id, state, note, at) VALUES (?,?,?,?)",
        (exp_id, state, note, time.strftime("%Y-%m-%d %H:%M:%S")))
    con.commit()
    con.close()


def list_experiments(limit: int = 20) -> list[dict]:
    con = _connect()
    rows = con.execute(
        "SELECT id, created_at, model, symbol, tf, status, n_samples,"
        " label_cfg, data_file FROM experiments ORDER BY id DESC LIMIT ?",
        (limit,)).fetchall()
    con.close()
    keys = ["id", "created_at", "model", "symbol", "tf", "status",
            "n_samples", "label_cfg", "data_file"]
    return [dict(zip(keys, r)) for r in rows]
