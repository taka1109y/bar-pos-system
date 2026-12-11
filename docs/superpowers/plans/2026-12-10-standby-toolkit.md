# 予備機への切り替え：予備機の仕組み 実装計画（計画②）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 予備機（Pi 4）で動かす仕組み（1分おきの写し取り・世代・戻せることの確かめ・通知と見張り・切り替えページと切り替え処理・店の外へのバックアップ）と、メイン機に置く写し出しスクリプトを作り、開発機（Mac）の上で試す。

**Architecture:** Python 3（標準ライブラリだけ）のパッケージ `deploy/standby/barstandby/` を、予備機の systemd の timer（毎分・毎時・毎日）と常駐の Web から呼ぶ。外部コマンド（ssh・docker・arping・ip・systemctl・restic）は `Runner` を通して呼び、テストでは偽物に差し替える。メイン機側は単独のスクリプト `deploy/standby/main/bar-pos-export` 1本（forced command と sudo で、決まった読み取りだけを行う）。切り替えページは root でないユーザーで動き、root の処理は sudo で許した2つのサブコマンドだけを呼ぶ。

**Tech Stack:** Python 3.12 互換（標準ライブラリのみ）・unittest・systemd・OpenSSH・PostgreSQL 16（`pg_dump -Fc`／`pg_restore`）・iputils の arping・restic

**Spec:** `docs/superpowers/specs/2026-12-10-standby-failover-design.md`（§1〜§6・§8〜§9・セキュリティ）

**計画の分け方:** 計画①＝画面の手当て（`2026-12-10-standby-client-recovery.md`）、計画②＝この文書（開発機の上で作って試すところまで）、計画③＝店での導入（下の「計画③に回すこと」）

**設計者の判断（spec が実装者に任せた点）:**
- 言語は Python 3 の標準ライブラリだけ（予備機の Ubuntu 24.04 に最初から入っている。予備機に Node や pip の依存を足さない）
- 中身が変わったかは PostgreSQL の WAL の位置（`pg_current_wal_lsn()`）で判断する（`pg_dump` の出力には作成時刻が入るため、出力の比較では判断できない）
- 写しの完了の確かめは、メイン機が送った大きさと sha256 を最終行で知らせ、受け取った側が照合する形（メイン機にファイルを作らない）
- メイン機の空きと版も同じ写し出しスクリプトの `status` で受け取る（メイン機への変更は spec のとおり、ユーザー・鍵・スクリプト・sudo 1行だけ）
- メイン機の確認は既存の `GET /api/tables`（nginx → server → DB まで通る）を使い、`/api/health` は足さない
- 確かめは毎時30分、新しい写しがあるときだけ。日ごとの世代は営業日（9:00 区切り。分析サイトと同じ）で選ぶ
- 暗証番号は4〜8桁、5回続けて間違えたら5分受け付けない。照合は root 側で行う
- 通知の念押しは、メイン機の停止とぶつかりが60分ごと、ほかは24時間ごと

## Global Constraints

- Python は 3.12 互換・標準ライブラリだけ（pip を使わない）。Mac では `/usr/local/bin/python3`（3.14）で走らせる。3.13 以降にしか無い機能は使わない
- テストの実行: `cd deploy/standby && python3 -m unittest discover -s tests -t . -v`。単体テストは 127.0.0.1 以外のネットワーク・root・本物の ssh/arping/ip/systemctl/restic を使わない（`FakeRunner` などの偽物を使う）
- 公開リポジトリ: 本番の IP・ホスト名・ログインできるユーザー名・URL・パスワード・鍵を書かない。見本の値は `MAIN_IP`・`STANDBY_IP`・`<export-user>`。予備機の Web 用のシステムユーザー（ログイン不可）は `barstandby` と書く
- 秘密（Discord の Webhook URL・メンション先・見張りサービスの URL・暗証番号・restic の保存先の鍵とパスワード）は、root だけが読めるファイル（0600）からだけ読む。ログ・通知・画面・例外の文面に出さない
- 予備機の上の置き場所（コードの既定値。設置は計画③）: パッケージ `/usr/local/lib/bar-pos-standby/barstandby/`、コマンド `/usr/local/sbin/bar-pos-standby`、設定 `/etc/bar-pos-standby/standby.conf`（0644）、秘密 `/etc/bar-pos-standby/{secrets.conf,pin.json,offsite.env,restic-password}`（0600）、SSH `/etc/bar-pos-standby/ssh/{id_ed25519,known_hosts}`、データ `/var/lib/bar-pos-standby/{snapshots,incoming,uploads,state}`、進み具合 `/run/bar-pos-standby/`（コードが必要なときに作る。systemd の `RuntimeDirectory` はユニットが止まると消えるので使わない）
- メイン機の上（設置は計画③・承認のうえ）: `/usr/local/sbin/bar-pos-export`（root 0755）、`/etc/sudoers.d/bar-pos-export`（1行）、写し出し用ユーザーの `authorized_keys`（1行）
- 既存のファイルは、`.gitignore` に `__pycache__/` を1行足すほかは変えない。新しいファイルは `deploy/standby/` の下だけ
- 時刻はすべて JST（`Asia/Tokyo`）。通知と画面の時刻は `M/D HH:MM`（写しの時刻は `M/D HH:MM:SS`）。切り替えページの「切り替え」の時刻だけ `HH:MM`
- 文言は下の「通知の文面」「切り替えページの文面」のまま
- 結合試験（Task 7）は既存のコンテナ `bar-pos-postgres` だけを使い、一時 DB `standby_it_src`・`standby_it_dst` を作って試験の最後に必ず消す。**ユーザーの了承を得てから**走らせる（得ていなければ飛ばして、そう記録する）。止まっていたコンテナは試験のあとに止め直す
- 本番機と予備機には触れない。push しない
- コメント・文言・コミットメッセージは日本語

## Review Focus

1. 写し取りの途中で予備機のディスクが一杯になる → `.part` を消し、正式名にしない（Task 3 `test_pull_disk_full_removes_part`）
2. 月曜の定休日などで何日も中身が変わらない → 「写し取りの失敗」の誤報を出さず、最新の写しを消さない（Task 4 `test_long_closure_keeps_latest`・Task 8 `test_unchanged_for_days_is_not_a_failure`）
3. 切り替えボタンが2台からほぼ同時に押される → 切り替えは1回だけ走る（Task 10 `test_second_run_refused_while_locked`・Task 11 `test_request_refused_when_in_progress`）
4. 本番中の予備機が再起動したとき、直したメイン機がすでに LAN につながっている → `MAIN_IP` を名乗らず、ぶつかりを知らせる（Task 10 `test_boot_does_not_take_ip_when_main_present`）
5. 通知の送信に失敗する（回線断・Discord の不調）→ ログに Webhook URL を出さない（Task 6 `test_failure_log_has_no_url`）

## 通知の文面（`barstandby/messages.py`。Task 6 が作り、Task 7・8・10・12 が使う）

| 関数（AlertBook の key） | 文面 | 念押し | メンション |
|---|---|---|---|
| `main_down(since)`（main_down） | `メイン機のレジが止まっています（{since} から）。店では手順書を見て、切り替えページを開いてください。` | 60分ごと `main_down_remind(since)`＝`メイン機のレジはまだ止まっています（{since} から）。` | 付ける |
| `main_up(now)` | `メイン機のレジが戻りました（{now}）。` | — | — |
| `pull_failing(since)`（pull_failing） | `予備機への写し取りが {since} から失敗しています。` | 60分ごと（同じ文） | — |
| `pull_ok()` | `予備機への写し取りが戻りました。` | — | — |
| `restore_check_failed(now)`（restore_check_failed） | `予備機の写しを戻す確認に失敗しました（{now}）。` | — | — |
| `restore_check_ok()` | `予備機の写しを戻す確認が通りました。` | — | — |
| `offsite_failed(now)`（offsite_failed） | `店の外へのバックアップに失敗しました（{now}）。` | — | — |
| `offsite_ok()` | `店の外へのバックアップが戻りました。` | — | — |
| `disk_low(machine, pct)`（disk_low_main／disk_low_standby） | `{machine}のディスクの空きが少なくなっています（残り {pct}%）。`（machine は `メイン機`／`予備機`） | 24時間ごと | — |
| `disk_ok(machine)` | `{machine}のディスクの空きが戻りました。` | — | — |
| `storage_error(now)`（storage_error） | `予備機の SD カードに異常が出ています（{now}）。予備機の交換を検討してください。` | 24時間ごと | — |
| `ip_conflict(which)`（ip_conflict） | `店内で IP アドレスがぶつかっています（{which}）。オーナーに連絡してください。`（which は `予備機の IP`／`メイン機の IP`。番号は書かない） | 60分ごと | 付ける |
| `ip_conflict_ok()` | `IP アドレスのぶつかりが解消しました。` | — | — |
| `version_mismatch()`（version_mismatch） | `予備機のアプリの版がメイン機と違います。デプロイの手順に沿って予備機も更新してください。` | 24時間ごと | — |
| `version_ok()` | `予備機のアプリの版がメイン機と同じに戻りました。` | — | — |
| `pg_too_old()`（pg_too_old） | `予備機の PostgreSQL がメイン機より古いため、写しを戻せない可能性があります。` | 24時間ごと | — |
| `pg_ok()` | `予備機の PostgreSQL の版の問題が解消しました。` | — | — |
| `failover_done(snapshot_at)` | `予備機に切り替えました（写しの時刻 {snapshot_at}）。抜いたメイン機は、つながずにそのまま置いておいてください。` | — | 付ける |
| `failover_failed(step_label)` | `予備機への切り替えに失敗しました（{step_label}）。オーナーに連絡してください。` | — | 付ける |
| `active_remind(since)`（active_on_standby） | `予備機で営業中です（{since} に切り替え）。メイン機を戻す作業が残っています。` | 24時間ごと（初回は送らない） | — |
| `demoted()` | `予備機を待機に戻しました。` | — | — |

## 切り替えページの文面（`web.page_state`。上から順に最初に当てはまるもの）

| key | 条件 | message | ボタン |
|---|---|---|---|
| `active` | 本番中 | `予備機で営業中です（切り替え {HH:MM}）` | 押せない |
| `running` | 切り替えの進み具合が running | `切り替えています…（ほかの画面は触らずに待ってください）` | 押せない |
| `no_snapshot` | 写しが無い | `写しがありません。切り替えできません。オーナーに連絡してください` | 押せない |
| `main_up` | メイン機のレジが応答する | `メイン機は動いています。切り替えは不要です` | 押せない |
| `unknown` | ARP の確認ができない | `メイン機の状態を確かめられません。オーナーに連絡してください` | 押せない |
| `unplug` | ARP にメイン機がいる | `メイン機の電源を抜いてください` | 押せない |
| `locked` | 暗証番号のロック中 | `暗証番号を続けて間違えたため、{HH:MM} まで押せません` | 押せない |
| `ready` | 上のどれでもない | `メイン機の電源が抜けていることを確かめてから押してください` | 押せる（暗証番号つき） |

- 写しの行（`snapshot_line`、写しがあればいつも出す）: `最新の写し {M/D HH:MM:SS}（{n} 分前・1分おきに確認中）`。中身が変わらない間は新しい写しを作らないので、n が大きいだけでは異常ではない
- 警告（`warnings`、ボタンは止めない）: 版が違う `予備機のアプリの版がメイン機と違います（切り替えはできます。あとでオーナーに知らせてください）`／最後に写し取りの確認が通った時刻（`last_pull_ok_at`）から `pull_stale_minutes` 分以上 `写し取りが {n} 分間できていません（最新の写しより後の変更は入っていません）`／前回の切り替えが失敗 `前回の切り替えは失敗しました（{step_label}）。オーナーに連絡してください`
- 切り替えのあと（`after`。running・done・active のとき）: 完了したら `レジ画面を開き直してください`、`写しの時刻 {M/D HH:MM:SS}（この時刻より後の注文・会計は入っていない可能性があります）`、開いている卓の表（卓・人数・合計・最後の注文）、手順ごとの進み具合
- ボタンの文字 `予備機に切り替える`。押した結果の reason: `bad_pin`→`暗証番号が違います`、`locked`→`暗証番号を続けて間違えたため、しばらく押せません`、`not_set`→`暗証番号が設定されていません。オーナーに連絡してください`、`ok`→（進み具合の表示へ）、ほか→`状態が変わりました。画面の案内に従ってください`

---

### Task 1: 土台（設定・秘密・状態ファイル・時計・外部コマンド・テストの道具）

**Files:**
- Create: `deploy/standby/barstandby/__init__.py`（空）・`clock.py`・`config.py`・`state.py`・`runner.py`
- Create: `deploy/standby/standby.conf.example`（下の表の全項目。必須の3つは `MAIN_IP`・`<export-user>`・`STANDBY_IP`）
- Create: `deploy/standby/tests/__init__.py`（空）・`tests/helpers.py`・`tests/test_foundation.py`
- Modify: `.gitignore`（末尾に `__pycache__/` を1行足す）

**Interfaces（Produces）:**
- `clock.JST`、`clock.now() -> datetime`（JST の aware）、`clock.md_hm(dt) -> str`（`12/10 21:06`）、`clock.md_hms(dt) -> str`、`clock.hm(dt) -> str`、`clock.iso(dt) -> str`、`clock.parse_iso(s: str) -> datetime`
- `config.ConfigError(Exception)`（属性 `key: str`。文面に設定の値を入れない）
- `config.Config`（frozen dataclass）と `config.load_config(path: Path) -> Config`（INI。必須以外は既定値）:

| INI | フィールド | 既定 |
|---|---|---|
| `main.ip` / `main.ssh_user` | `main_ip` / `ssh_user` | 必須 |
| `main.ssh_key` / `main.known_hosts` | `ssh_key` / `known_hosts`（Path） | `/etc/bar-pos-standby/ssh/id_ed25519` / `…/ssh/known_hosts` |
| `standby.ip` | `standby_ip` | 必須 |
| `standby.interface` / `standby.prefix_len` | `interface` / `prefix_len` | `eth0` / `24` |
| `standby.repo_dir` / `standby.compose_project` | `repo_dir`（Path） / `compose_project` | `/opt/bar-pos-system` / `bar-pos-system` |
| `standby.data_dir` / `standby.run_dir` | `data_dir` / `run_dir`（Path） | `/var/lib/bar-pos-standby` / `/run/bar-pos-standby` |
| `standby.db_container` / `db_user` / `db_name` / `check_db_name` | 同名 | `bar-pos-postgres` / `bar` / `bardb` / `bardb_check` |
| `standby.export_script` | `export_script`（Path） | `/usr/local/sbin/bar-pos-export` |
| `web.port` / `web.root_helper` / `web.use_sudo` | `web_port` / `root_helper`（Path） / `web_use_sudo` | `8080` / `/usr/local/sbin/bar-pos-standby` / `true` |
| `files.secrets` / `files.pin` / `files.offsite_env` | `secrets_file` / `pin_file` / `offsite_env_file`（Path） | `/etc/bar-pos-standby/secrets.conf` / `…/pin.json` / `…/offsite.env` |
| `keep.all_hours` / `hourly_hours` / `daily_days` / `day_boundary_hour` | `keep_all_hours` / `keep_hourly_hours` / `keep_daily_days` / `day_boundary_hour` | `2` / `48` / `30` / `9` |
| `alerts.main_down_after` / `remind_minutes` / `pull_stale_minutes` / `disk_free_min_pct` | 同名 | `3` / `60` / `5` / `15` |
| `intervals.image_sync_minutes` | 同名 | `10` |
| `pin.max_failures` / `pin.lock_minutes` | `pin_max_failures` / `pin_lock_minutes` | `5` / `5` |

  - 派生（property）: `snapshots_dir`・`incoming_dir`・`uploads_dir`・`state_dir`（`data_dir` の下の同名）、`active_file`（`state_dir/'active.json'`）、`main_health_url`（`f'http://{main_ip}/api/tables'`）、`compose_argv`（`['docker', 'compose', '-p', compose_project, '--project-directory', str(repo_dir), '-f', str(repo_dir/'docker-compose.yml'), '-f', str(repo_dir/'deploy/standby/compose.standby.yml')]`）
- `config.Secrets(discord_webhook_url: str|None, discord_mention: str, healthcheck_ping_url: str|None)`、`config.load_secrets(path: Path) -> Secrets`（INI `[discord] webhook_url, mention`・`[healthcheck] ping_url`。空なら None。Webhook は `https://discord.com/api/webhooks/` か `https://discordapp.com/api/webhooks/`、見張りは `https://hc-ping.com/` で始まらなければ ConfigError）、`config.check_private(path: Path) -> None`（`st_mode & 0o077` が0でなければ ConfigError）
- `state.read_json(path: Path, default)`、`state.write_json(path: Path, obj, mode: int = 0o640) -> None`（同じフォルダの一時ファイルに書いて fsync し rename。フォルダが無ければ作る）
- `runner.Result(returncode: int, stdout: bytes, stderr: bytes)`、`runner.Runner().run(argv, *, timeout, input=None, stdin_path=None, env=None) -> Result`、`runner.Runner().run_to_file(argv, dest: Path, *, timeout, env=None) -> Result`（stdout をファイルへ、stderr は受け取る）。時間切れは止めて 124、コマンドが無ければ 127
- `tests/helpers.py`: `at(y, m, d, H, M, S=0) -> datetime`（JST）、`make_config(tmp: Path, **overrides) -> Config`（tmp の下に data_dir・run_dir を置く設定を書いて読む）、`FakeRunner(rules)`（`rules` は `[(argv の先頭, Result か callable(argv, kwargs) -> Result), ...]`。最長の先頭一致で答え、一致しなければ AssertionError。`calls`（argv の並び）と `kwargs` を記録。`run_to_file` は rule の Result の stdout を dest に書く。callable は例外を投げてもよい）

- [ ] **Step 1: テストを書く**（`tests/test_foundation.py`）

```python
def test_example_config_loads(self):
    c = load_config(Path('standby.conf.example'))
    self.assertEqual((c.main_ip, c.ssh_user, c.standby_ip), ('MAIN_IP', '<export-user>', 'STANDBY_IP'))
    self.assertEqual((c.keep_all_hours, c.keep_hourly_hours, c.keep_daily_days, c.day_boundary_hour), (2, 48, 30, 9))
    self.assertEqual((c.main_down_after, c.remind_minutes, c.pull_stale_minutes, c.disk_free_min_pct), (3, 60, 5, 15))
    self.assertEqual((c.pin_max_failures, c.pin_lock_minutes, c.web_port), (5, 5, 8080))
    self.assertEqual(c.main_health_url, 'http://MAIN_IP/api/tables')
def test_missing_required_key(self):      # [main] ip が無い → ConfigError、e.key == 'main.ip'
def test_secrets_must_be_private(self):   # 0o640 → ConfigError
def test_secrets_bad_url_not_echoed(self):  # webhook_url = https://evil.example/x?t=SECRETTOKEN → ConfigError、'SECRETTOKEN' not in str(e)
def test_secrets_valid(self):             # https://discord.com/api/webhooks/1/abc と https://hc-ping.com/uuid → そのまま入る
def test_write_json_is_atomic(self):      # json.dump を途中で例外にする → 元の中身のまま、一時ファイルが残らない
def test_runner_timeout_is_124(self):     # Runner().run(['sleep', '5'], timeout=0.2).returncode == 124
def test_runner_missing_command_is_127(self)
def test_md_hm(self):                     # md_hm(at(2026, 12, 10, 21, 6)) == '12/10 21:06'
```

- [ ] **Step 2: 失敗を確かめる** — Run: `cd deploy/standby && python3 -m unittest discover -s tests -t . -v` / Expected: FAIL（`barstandby` が無い）
- [ ] **Step 3: 実装する**（上の Interfaces のとおり）
- [ ] **Step 4: 通ることを確かめる** — 同じコマンド / Expected: すべて PASS
- [ ] **Step 5: Commit** — `git add .gitignore deploy/standby` / `git commit -m "feat(standby): 予備機の仕組みの土台（設定・状態・外部コマンド）を追加"`

### Task 2: メイン機側の写し出しスクリプト

**Files:**
- Create: `deploy/standby/main/bar-pos-export`（実行可能・`#!/usr/bin/python3`。`barstandby` を import しない＝この1本だけをメイン機へ置ける）
- Create: `deploy/standby/main/authorized_keys.example`・`deploy/standby/main/sudoers.example`
- Create: `deploy/standby/tests/fakes/fake_docker.py`（実行可能）
- Test: `deploy/standby/tests/test_export.py`

**Interfaces（Produces）:**
- 呼び方: `bar-pos-export "<コマンド>"`（引数は1つ＝SSH_ORIGINAL_COMMAND の文字列そのもの。最初の空白で分ける）。終了コード 0=成功・1=失敗・2=受け付けない
- `safe_name(name: str) -> bool`: 空でない・UTF-8 で255バイト以下・`/`・NUL・制御文字（0x00–0x1f・0x7f）を含まない・`.` で始まらない

| コマンド | stdout | stderr の最終行（成功時） |
|---|---|---|
| `status` | 1行の JSON `{"commit": str, "pg_version_num": int, "disk_free_pct": int}` | — |
| `lsn` | `<LSN>\n` | — |
| `db` | `pg_dump -Fc` の出力そのもの | `BARPOS-EXPORT-OK sha256=<hex64> bytes=<n> lsn=<LSN>`（LSN は pg_dump の直前に読んだもの） |
| `images-manifest` | 1行1件の JSON `{"name", "size", "mtime"(int)}`。安全な名前の通常ファイルだけ（シンボリックリンクは除く）、名前順 | — |
| `image <name>` | ファイルの中身（`O_NOFOLLOW` で開き、通常ファイルだけ） | `BARPOS-EXPORT-OK sha256=<hex64> bytes=<n>` |

- 外部コマンド（`settings` で組み立てる）: `[docker, 'exec', container, 'psql', '-U', db_user, '-d', db_name, '-At', '-c', 'SELECT pg_current_wal_lsn()']`（`'SHOW server_version_num'` も同じ形）、`[docker, 'exec', container, 'pg_dump', '-Fc', '-U', db_user, db_name]`、画像の場所 `[docker, 'inspect', '-f', '{{range .Mounts}}{{if eq .Destination "/app/uploads"}}{{.Source}}{{end}}{{end}}', server_container]`、版 `[git, '-c', f'safe.directory={repo_dir}', '-C', repo_dir, 'rev-parse', 'HEAD']`、空き `shutil.disk_usage(disk_path)`
- `settings` の既定 `{"docker": "docker", "git": "git", "container": "bar-pos-postgres", "server_container": "bar-pos-server", "db_user": "bar", "db_name": "bardb", "repo_dir": "/opt/bar-pos-system", "disk_path": "/"}`。環境変数 `BARPOS_EXPORT_SETTINGS` が JSON ファイルを指せば、その値で上書きする（テストと、本番中の予備機が自分の DB を写すときに使う。メイン機では sudo が環境変数を消すので効かない）
- `authorized_keys.example`（1行）: `from="STANDBY_IP",restrict,command="sudo -n /usr/local/sbin/bar-pos-export \"$SSH_ORIGINAL_COMMAND\"" ssh-ed25519 <予備機の公開鍵> bar-pos-standby`
- `sudoers.example`（コメント以外は1行）: `<export-user> ALL=(root) NOPASSWD: /usr/local/sbin/bar-pos-export`
- `fake_docker.py`: `psql … SELECT pg_current_wal_lsn()` → `0/16B3748`、`SHOW server_version_num` → `160014`、`pg_dump` → 環境変数 `FAKE_DUMP`（既定 `PGDMP-fake`）。`FAKE_FAIL=pg_dump` なら途中まで出して終了コード1。`inspect` → 環境変数 `FAKE_UPLOADS`

- [ ] **Step 1: テストを書く**（スクリプトを `[sys.executable, 'main/bar-pos-export', cmd]` で動かし、設定 JSON で docker を偽物に、repo_dir を一時の git リポジトリに向ける）

```python
def test_db_streams_dump_with_ok_trailer(self):
    rc, out, err = self.export('db')
    self.assertEqual((rc, out), (0, b'PGDMP-fake'))
    self.assertIn(f'BARPOS-EXPORT-OK sha256={hashlib.sha256(b"PGDMP-fake").hexdigest()} bytes=10 lsn=0/16B3748', err)
def test_db_failure_has_no_ok_trailer(self):   # FAKE_FAIL=pg_dump → rc == 1、'BARPOS-EXPORT-OK' not in err
def test_lsn(self):                            # out == b'0/16B3748\n'
def test_status(self):                         # commit は一時リポジトリの HEAD、pg_version_num == 160014、0 <= disk_free_pct <= 100
def test_manifest_lists_safe_regular_files_only(self):
    # uploads に beer.jpg・ビール_1.png・.hidden・link.jpg（beer.jpg へのシンボリックリンク）
    # → name の並び == ['beer.jpg', 'ビール_1.png']、size と int の mtime がある
def test_image_streams_file_with_trailer(self)
def test_image_rejects_traversal_and_symlink(self):
    # 'image ../etc/passwd'・'image link.jpg'・'image a/b.jpg'・'image .hidden'・'image ' → rc == 2 かつ out == b''
def test_unknown_commands_rejected(self):
    # ''・'bash'・'db; rm -rf /'・'lsn extra'・'status x' → rc == 2
def test_examples(self):                       # authorized_keys.example と sudoers.example が上の1行どおり
```

- [ ] **Step 2: 失敗を確かめる** — Run: `cd deploy/standby && python3 -m unittest tests.test_export -v` / Expected: FAIL（スクリプトが無い）
- [ ] **Step 3: 実装する**（`db` は pg_dump の stdout を 64KiB ずつ読み、そのまま stdout へ書きながら sha256 と大きさを数える。終了コードが0のときだけ最終行を書く）
- [ ] **Step 4: 通ることを確かめる** — 同じコマンド / Expected: PASS。続けて全体のテストも PASS
- [ ] **Step 5: Commit** — `git add deploy/standby/main deploy/standby/tests` / `git commit -m "feat(standby): メイン機の写し出しスクリプト（読み取り専用）を追加"`

### Task 3: 受け取りと、DB の写し取り

**Files:**
- Create: `deploy/standby/barstandby/transport.py`・`snapshots.py`
- Modify: `deploy/standby/tests/helpers.py`（`FakeTransport` を足す）
- Test: `deploy/standby/tests/test_snapshots.py`

**Interfaces:**
- Consumes: Task 1 の `Config`・`Runner`・`Result`・`clock`
- Produces:
  - `transport.parse_trailer(stderr: bytes) -> dict | None`（`{'sha256': str, 'bytes': int, 'lsn': str|None}`）
  - `transport.Fetched(ok: bool, reason: str|None, sha256=None, nbytes=None, lsn=None)`。reason は `'exit:<n>'`・`'no-trailer'`・`'size'`・`'hash'`・`'disk'`
  - `transport.verify(result: Result, dest: Path) -> Fetched`
  - `transport.SshTransport(cfg, runner)`: `argv(command) -> list[str]`、`call(command, timeout=20) -> Result`、`fetch_to_file(command, dest, timeout=50) -> Fetched`（書き込みの OSError は reason `'disk'`）
  - `transport.LocalTransport(cfg, runner, settings_path: Path|None = None)`: 同じメソッド。argv は `[sys.executable, str(cfg.export_script), command]`、`settings_path` があれば環境変数 `BARPOS_EXPORT_SETTINGS` に入れる
  - SSH の argv（固定）: `['ssh', '-i', str(cfg.ssh_key), '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes', '-o', f'UserKnownHostsFile={cfg.known_hosts}', '-o', 'ConnectTimeout=5', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2', f'{cfg.ssh_user}@{cfg.main_ip}', command]`
  - `snapshots.Snapshot(name: str, path: Path, taken_at: datetime, lsn: str)`、`snapshot_name(taken_at, lsn) -> str`（`20261210T210600_0-16B3748.dump`。`/` は `-` に）、`parse_snapshot_name(name) -> tuple[datetime, str] | None`、`list_snapshots(cfg) -> list[Snapshot]`（古い順）、`latest(cfg) -> Snapshot | None`
  - `snapshots.PullOutcome(kind: str, name: str|None = None, reason: str|None = None)`（kind は `'new'|'unchanged'|'failed'`）
  - `snapshots.pull_db(cfg, transport, now) -> PullOutcome`: ①`call('lsn')`（失敗は failed）②最新の写しと LSN が同じなら unchanged（`db` は呼ばない）③`fetch_to_file('db', incoming_dir/'<name>.part')` が ok なら `snapshots_dir/snapshot_name(now, fetched.lsn)` へ rename。ダメなら `.part` を消して failed（`fetch_to_file` からの OSError もここで受けて failed・`'disk'`）④`incoming_dir` の1日より古い `.part` を消す
  - `tests/helpers.FakeTransport(lsn='0/16B3748', dump=b'PGDMP-fake', manifest=(), files=None, corrupt=(), raise_on=None)`: `call`・`fetch_to_file` を持ち、`calls` に記録する。`corrupt` に入れたコマンドは sha256 の合わない最終行を返し、`raise_on={'db': OSError(errno.ENOSPC, …)}` は dest を作ってから例外を投げる

- [ ] **Step 1: テストを書く**

```python
def test_ssh_argv(self):                        # SshTransport(cfg, FakeRunner([])).argv('db') == 上の固定の argv
def test_verify_rejects(self):                  # 終了コード1 → 'exit:1'、最終行なし → 'no-trailer'、bytes 違い → 'size'、sha256 違い → 'hash'
def test_ssh_fetch_disk_error(self):            # FakeRunner の run_to_file が OSError(ENOSPC) → Fetched.reason == 'disk'
def test_snapshot_name_roundtrip(self):
    self.assertEqual(snapshot_name(at(2026, 12, 10, 21, 6, 0), '0/16B3748'), '20261210T210600_0-16B3748.dump')
    self.assertEqual(parse_snapshot_name('20261210T210600_0-16B3748.dump'), (at(2026, 12, 10, 21, 6, 0), '0/16B3748'))
def test_pull_new(self):                        # kind 'new'、snapshots_dir に1件、incoming_dir は空
def test_pull_unchanged_when_lsn_same(self):    # 最新の写しの LSN と同じ → 'unchanged'、transport.calls == ['lsn']
def test_pull_failed_removes_part(self):        # corrupt=('db',) → 'failed'、incoming_dir は空、写しは増えない
def test_pull_disk_full_removes_part(self):     # raise_on={'db': ENOSPC} → 'failed'・reason 'disk'、.part も正式名も残らない
def test_pull_removes_stale_parts(self):        # 2日前の .part は消え、10分前の .part は残る
```

- [ ] **Step 2: 失敗を確かめる** — Run: `cd deploy/standby && python3 -m unittest tests.test_snapshots -v` / Expected: FAIL
- [ ] **Step 3: 実装する**
- [ ] **Step 4: 通ることを確かめる** — 同じコマンドと全体のテスト / Expected: PASS
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): DB の写し取り（中身が変わったときだけ・完了を確かめてから正式名）を追加"`

### Task 4: 世代

**Files:** Create `deploy/standby/barstandby/retention.py` / Test `deploy/standby/tests/test_retention.py`

**Interfaces:**
- Consumes: `snapshots.list_snapshots`、Config の `keep_*`・`day_boundary_hour`
- Produces: `retention.keep_set(times: list[datetime], now, *, all_hours: int, hourly_hours: int, daily_days: int, day_boundary_hour: int) -> set[datetime]`、`retention.prune(cfg, now) -> list[str]`（消した名前）
- 規則: ①一番新しいものは必ず残す ②`now - all_hours` より新しいものはすべて ③`now - hourly_hours` より新しいものは JST の1時間ごとに一番新しいもの ④`now - daily_days 日` より新しいものは営業日（`(t - day_boundary_hour 時間).date()`）ごとに一番新しいもの ⑤それより古いものは消す

- [ ] **Step 1: テストを書く**（`now = at(2026, 12, 10, 22, 0)`、既定値 2・48・30・9）

```python
def test_all_within_2_hours(self):              # 1分おき120件 → すべて残る
def test_newest_per_hour_within_48_hours(self): # [17:05, 17:50]（同じ時間帯） → 17:50 だけ
def test_business_day_boundary(self):           # [12/5 08:30, 12/5 09:30, 12/5 23:00] → 08:30（12/4 の営業日）と 23:00 が残り、09:30 は消える
def test_older_than_30_days_deleted(self):      # [now-40日, now-35日, now-3日] → now-3日 だけ
def test_long_closure_keeps_latest(self):       # [now-40日] だけ → 残る
def test_prune_deletes_files(self):             # 消した名前を返し、そのファイルだけが無くなる
```

- [ ] **Step 2: 失敗を確かめる** — Run: `cd deploy/standby && python3 -m unittest tests.test_retention -v` / Expected: FAIL
- [ ] **Step 3: 実装する**
- [ ] **Step 4: 通ることを確かめる** — 同じコマンドと全体のテスト / Expected: PASS
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): 写しの世代（2時間・48時間・30日）を残して古いものを消す"`

### Task 5: 画像の差分

**Files:** Create `deploy/standby/barstandby/names.py`・`images.py` / Test `deploy/standby/tests/test_images.py`

**Interfaces:**
- Consumes: Transport（Task 3）、Config の `uploads_dir`・`incoming_dir`
- Produces: `names.safe_name(name: str) -> bool`（Task 2 と同じ規則）、`images.ImagesOutcome(fetched: list[str], failed: list[str], rejected: list[str])`、`images.sync_images(cfg, transport) -> ImagesOutcome` — `images-manifest` を読み、手元に無い・大きさか mtime が違うものだけ `image <name>` で `incoming_dir/<name>.part` に取り、確かめてから `uploads_dir/<name>` へ rename して mtime を合わせる。安全でない名前は rejected（メイン機が乗っ取られても予備機の別の場所へ書かせない）。手元のファイルは消さない

- [ ] **Step 1: テストを書く**

```python
def test_safe_name_matches_export(self):  # 同じ表で names.safe_name と bar-pos-export の safe_name（importlib で読み込む）が一致
    # 'beer.jpg' T・'ビール_1.png' T・'' F・'.x' F・'a/b' F・'../x' F・'a\x00b' F・'a\nb' F・'x'*256 F
def test_fetches_missing_and_changed_only(self):  # a.jpg 同じ・b.jpg 無い・c.jpg 大きさ違い → fetched == ['b.jpg', 'c.jpg']、b.jpg の mtime がメイン機の値
def test_hostile_names_rejected(self):    # ['../evil', '/etc/passwd', 'a/b.jpg', '.x'] → rejected がその4つ、uploads_dir の外に何もできない
def test_failed_fetch_keeps_old_file(self)
def test_never_deletes_local_files(self)
```

- [ ] **Step 2〜4:** `cd deploy/standby && python3 -m unittest tests.test_images -v` で FAIL → 実装 → 全体のテストで PASS
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): メニュー画像の差分を写す（危ない名前は受け取らない）"`

### Task 6: 通知（文面・Discord・見張りサービス・送りすぎない仕組み）

**Files:** Create `deploy/standby/barstandby/messages.py`・`notify.py`・`alerts.py` / Test `deploy/standby/tests/test_notify.py`・`test_alerts.py`

**Interfaces:**
- Consumes: `clock`
- Produces:
  - `messages.*`（上の「通知の文面」の表の関数。since・now は datetime を受けて `M/D HH:MM`、snapshot_at は `M/D HH:MM:SS` にする）
  - `notify.USER_AGENT = 'bar-pos-standby/1.0'`（Discord は urllib の既定の User-Agent を拒むことがあるため必ず付ける）
  - `notify.send_discord(url: str, content: str, timeout: float = 10) -> bool`（POST・JSON `{"content": content}`・2xx で True）、`notify.ping(url: str, timeout: float = 10) -> bool`（GET・2xx で True）。失敗は False を返し、ログには例外の型名と HTTP の状態コードだけを出す（URL も例外の文面も出さない）
  - `alerts.AlertBook(path: Path, send: Callable[[str], bool], mention: str = '')`:
    - `fire(key, message, now, *, mention=False, remind_every: timedelta|None = None, remind_message: str|None = None, silent_first=False) -> bool` — 新しく起きたときに1回送る（`silent_first` なら送ったことにして送らない）。起きている間は `remind_every` ごとに `remind_message`（無ければ message）を送る
    - `clear(key, now, message: str|None = None) -> bool` — 起きていたときだけ message を送って消す
    - `is_active(key) -> bool`、`pause(until: datetime)`、`resume()`、`paused(now) -> bool`
    - `send_now(message, *, mention=False) -> bool` — 一時停止中でも送る（切り替えの完了と失敗に使う）
    - 送信に失敗したら「送った」と記録せず、次の呼び出しでまた試す。一時停止中は状態だけを記録して送らず、明けたあと最初の呼び出しで送る（clear の文は一時停止中なら送らない）。`mention=True` の文の先頭に `mention + ' '`（mention が空なら付けない）
    - 状態は `path` の JSON `{"paused_until": iso|null, "alerts": {key: {"since": iso, "last_sent_at": iso|null}}}`

- [ ] **Step 1: テストを書く**

```python
# notify（127.0.0.1 の http.server で受ける）
def test_discord_posts_json_with_user_agent(self):  # POST、body == {"content": "テスト"}、Content-Type が application/json、User-Agent == 'bar-pos-standby/1.0'
def test_ping_gets(self)
def test_failure_returns_false(self):               # 500 → False
def test_failure_log_has_no_url(self):              # 'SECRETTOKEN' を含む URL を閉じたポートへ → False、assertLogs の出力に 'SECRETTOKEN' が無い
# alerts（send は記録するだけの偽物）
def test_fire_sends_once(self)                      # fire×2 → 1回
def test_remind_after_interval(self)                # fire(t0)・fire(t0+59分) → 1回、fire(t0+60分) → 2回目は remind_message
def test_clear_sends_recovery_once(self)            # fire → clear(message) → clear → 計2回
def test_mention_prefix(self)                       # mention '<@1>'・fire(mention=True) → '<@1> ' で始まる
def test_silent_first(self)                         # silent_first=True → 0回、remind_every 後に1回
def test_pause_then_send_after(self)                # pause(t0+30分) → fire(t0) 0回 → fire(t0+31分) 1回
def test_failed_send_is_retried(self)               # send が False → 次の fire でまた送る
def test_send_now_ignores_pause(self)
def test_message_copy(self):
    self.assertEqual(messages.main_down(at(2026, 12, 10, 21, 6)), 'メイン機のレジが止まっています（12/10 21:06 から）。店では手順書を見て、切り替えページを開いてください。')
    self.assertEqual(messages.failover_done(at(2026, 12, 10, 21, 5, 42)), '予備機に切り替えました（写しの時刻 12/10 21:05:42）。抜いたメイン機は、つながずにそのまま置いておいてください。')
```

- [ ] **Step 2〜4:** `python3 -m unittest tests.test_notify tests.test_alerts -v` で FAIL → 実装 → 全体のテストで PASS
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): Discord への通知と、同じ通知を送りすぎない仕組みを追加"`

### Task 7: 予備機の DB 操作と、戻せることの確かめ（＋結合試験）

**Files:** Create `deploy/standby/barstandby/db.py`・`restorecheck.py` / Test `deploy/standby/tests/test_db.py`・`test_integration_pg.py`

**Interfaces:**
- Consumes: `Runner`・`Config`・`snapshots.latest`・`AlertBook`・`messages`
- Produces:
  - `db.DbError(Exception)`、`db.DB_NAME_RE = r'^[a-z_][a-z0-9_]*$'`
  - `db.psql(runner, cfg, dbname, sql, timeout=60) -> Result`: `['docker', 'exec', '-i', cfg.db_container, 'psql', '-U', cfg.db_user, '-d', dbname, '-v', 'ON_ERROR_STOP=1', '-At', '-c', sql]`
  - `db.wait_ready(runner, cfg, timeout_s=60, sleep=time.sleep) -> bool`: `['docker', 'exec', cfg.db_container, 'pg_isready', '-U', cfg.db_user]` を2秒おき
  - `db.recreate_database(runner, cfg, dbname) -> None`: DB `postgres` で `DROP DATABASE IF EXISTS {dbname} WITH (FORCE)` → `CREATE DATABASE {dbname} OWNER {cfg.db_user}`。名前が `DB_NAME_RE` に合わなければ ValueError（コマンドは呼ばない）。失敗は DbError
  - `db.restore_dump(runner, cfg, dump: Path, dbname) -> Result`: `['docker', 'exec', '-i', cfg.db_container, 'pg_restore', '-U', cfg.db_user, '-d', dbname, '--exit-on-error']`・`stdin_path=dump`・timeout 600
  - `db.table_counts(runner, cfg, dbname) -> dict[str, int]`（1回の `SELECT json_build_object(...)` で `tables`・`menu_items`・`orders`・`order_items`・`system_settings`）
  - `db.open_tables(runner, cfg, dbname) -> list[dict]`（`{"id", "name", "guest_count", "total", "last_order"}`。SQL は下）
  - `db.server_version_num(runner, cfg) -> int | None`
  - `restorecheck.CheckOutcome(kind: str, name=None, counts=None, reason=None)`（`'ok'|'failed'|'skipped'`）
  - `restorecheck.run_restore_check(cfg, runner, alerts, now) -> CheckOutcome` — 写しが無いか、最新の写しが前回確かめたものと同じなら skipped（間隔は timer が決める＝毎時30分。経過時間では飛ばさない：timer のずれで前回から59分台でも確かめる）。それ以外は `check_db_name` を作り直して戻し、件数を取る。合格は「`pg_restore` の終了コード0・5つの件数がそろう・`tables >= 1` かつ `system_settings >= 1`」。`state_dir/'restorecheck.json'`（`last_checked_name`・`last_checked_at`・`last_result`・`counts`）に残し、`restore_check_failed` を fire／合格で clear（`restore_check_ok()`）

```sql
SELECT COALESCE(json_agg(row_to_json(x) ORDER BY x.id), '[]'::json) FROM (
  SELECT t.id, t.name, o.guest_count, o.total_amount::float AS total,
         to_char(max(oi.created_at) AT TIME ZONE 'Asia/Tokyo', 'HH24:MI') AS last_order
  FROM orders o JOIN tables t ON t.id = o.table_id
  LEFT JOIN order_items oi ON oi.order_id = o.id
  WHERE o.status = 'open'
  GROUP BY t.id, t.name, o.id, o.guest_count, o.total_amount
) x
```

- [ ] **Step 1: 単体テストを書く**（`tests/test_db.py`・FakeRunner）

```python
def test_recreate_uses_force_and_owner(self):  # calls[0][-1] == 'DROP DATABASE IF EXISTS bardb_check WITH (FORCE)'、calls[1][-1] == 'CREATE DATABASE bardb_check OWNER bar'
def test_recreate_rejects_bad_name(self):      # 'x; drop' → ValueError、calls == []
def test_restore_streams_file(self):           # argv の最後が '--exit-on-error'、kwargs['stdin_path'] == dump
def test_check_ok_clears_alert(self)
def test_check_failed_fires_once(self)
def test_check_skipped_when_already_checked(self)
def test_check_runs_on_new_snapshot_59_minutes_later(self):  # 前回の確かめから59分でも、新しい写しがあれば確かめる
def test_check_requires_rows(self):            # tables が0 → failed
```

- [ ] **Step 2〜4:** `python3 -m unittest tests.test_db -v` で FAIL → 実装 → 全体のテストで PASS
- [ ] **Step 5: 結合試験を書く**（`tests/test_integration_pg.py`。`@unittest.skipUnless(os.environ.get('BARSTANDBY_IT') == '1', 'ユーザーの了承後に BARSTANDBY_IT=1 で走らせる')`）
  - setUpClass: `docker inspect -f '{{.State.Running}}' bar-pos-postgres` が `true` でなければ skip。`standby_it_src`・`standby_it_dst` を `recreate_database` で作り、src に `server/db/schema.sql` を `psql -v ON_ERROR_STOP=1` で流してから次を入れる（既定値の無い NOT NULL 列が増えていたら schema.sql を見て足す）。tearDownClass で2つとも必ず `DROP DATABASE IF EXISTS … WITH (FORCE)`

```sql
INSERT INTO tables (name, table_type, status) VALUES ('IT卓1', 'table', 'occupied'), ('IT卓2', 'table', 'available');
INSERT INTO categories (name, sort_order) VALUES ('ITカテゴリ', 1);
INSERT INTO menu_items (category_id, name, base_price, current_price, min_price, max_price)
  SELECT id, 'ITビール', 600, 600, 600, 600 FROM categories WHERE name = 'ITカテゴリ';
INSERT INTO orders (table_id, status, total_amount, guest_count) SELECT id, 'open', 1500, 2 FROM tables WHERE name = 'IT卓1';
INSERT INTO order_items (order_id, menu_item_id, quantity, unit_price, item_name) SELECT o.id, m.id, 1, 600, 'ITビール' FROM orders o, menu_items m;
INSERT INTO system_settings (key, value) VALUES ('it_marker', '1') ON CONFLICT (key) DO NOTHING;
```

```python
def test_pull_restore_and_read_back(self):
    # LocalTransport（export の設定 JSON: container=bar-pos-postgres・db_name=standby_it_src）で pull_db → 'new'
    # restore_dump(latest, 'standby_it_dst') の終了コード0
    # table_counts: tables 2・orders 1・order_items 1・menu_items 1・system_settings >= 1
    # open_tables → [('IT卓1', 2, 1500.0)]、last_order は 'HH:MM'
def test_truncated_dump_fails_restore(self):  # 写しの後ろ半分を切ったコピー → restore_dump の終了コードが0でない
```

- [ ] **Step 6: 結合試験を走らせる（ユーザーの了承後）** — `docker start bar-pos-postgres` → `pg_isready` が通るまで待つ → `cd deploy/standby && BARSTANDBY_IT=1 python3 -m unittest tests.test_integration_pg -v` / Expected: 2件 PASS → `docker exec bar-pos-postgres psql -U bar -d postgres -At -c "SELECT datname FROM pg_database WHERE datname LIKE 'standby_it_%'"` が空 → `docker stop bar-pos-postgres`
- [ ] **Step 7: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): 写しを確認用 DB に戻して確かめる（結合試験つき）"`

### Task 8: 見張りと毎分の処理

**Files:** Create `deploy/standby/barstandby/probe.py`・`monitor.py`・`tick.py` / Test `deploy/standby/tests/test_probe.py`・`test_tick.py`

**Interfaces:**
- Consumes: Task 1・3・4・5・6・7
- Produces:
  - `probe.http_ok(url: str, timeout: float = 5) -> bool`（200 のときだけ True）
  - `probe.arp_present(runner, cfg, ip) -> bool | None`: `['arping', '-D', '-q', '-c', '2', '-w', '3', '-I', cfg.interface, ip]` の終了コード 0→False（いない）・1→True（いる）・ほか→None（iputils の arping の決まり。予備機の上で計画③に確かめる）
  - `probe.announce_ip(runner, cfg, ip) -> None`: `['arping', '-U', '-c', '3', '-I', cfg.interface, ip]` と `['arping', '-A', '-c', '3', '-I', cfg.interface, ip]`
  - `probe.standby_commit(runner, cfg) -> str | None`: `['git', '-c', f'safe.directory={cfg.repo_dir}', '-C', str(cfg.repo_dir), 'rev-parse', 'HEAD']`
  - `monitor.disk_free_pct(path: Path) -> int`、`monitor.root_readonly(mounts_text: str) -> bool`（`/` の行のオプションに `ro`）、`monitor.storage_errors(kernel_text: str) -> list[str]`（`mmc`・`I/O error`・`EXT4-fs error` を含む行）
  - `tick.is_active(cfg) -> bool`（`cfg.active_file` がある）
  - `tick.run_tick(cfg, secrets, *, runner, http_get, transport_for, alerts, now, read_text=lambda p: Path(p).read_text()) -> dict`（手順ごとの結果。状態は `state_dir/'tick.json'` の `main_failures`・`last_pull_ok_at`・`first_seen_at`・`last_image_sync_at`・`main_status`・`main_status_at`）。`transport_for(active: bool) -> transport`（待機中は SshTransport、本番中は LocalTransport）
- 毎分の順番（各手順を try/except で包み、失敗しても次へ進む。例外はログに型名だけ）:
  1. 待機中だけ: `http_get(cfg.main_health_url)`。続けて失敗した回数を数え、`main_down_after` 回で `main_down`（mention・`remind_minutes` ごとに `main_down_remind`）、成功で clear（`main_up(now)`）
  2. 写し取り: `pull_db`。new・unchanged なら `last_pull_ok_at = now`。`now - (last_pull_ok_at または first_seen_at) >= pull_stale_minutes` 分で `pull_failing`（60分ごと）、成功で clear（`pull_ok()`）
  3. 待機中だけ・前回から `image_sync_minutes` 分たったとき（毎分の処理のずれで1回抜けないよう30秒の余裕を見る）: `call('status')` を `main_status` に残す。メイン機の空きが `disk_free_min_pct` 未満で `disk_low_main`、版が `standby_commit` と違えば `version_mismatch`、`db.server_version_num` がメイン機より小さければ `pg_too_old`（いずれも24時間ごと・戻れば clear）。続けて `sync_images`
  4. `retention.prune`
  5. 予備機の見張り: 空き（`disk_low_standby`）、`read_text('/proc/mounts')` と `['journalctl', '-k', '-p', 'err', '--since', '-15min', '--no-pager', '-q', '-o', 'cat']` で `storage_error`（24時間ごと）、`arp_present(cfg.standby_ip)` が True なら `ip_conflict('予備機の IP')`（mention・60分ごと）。本番中は `main_ip` も確かめる（`メイン機の IP`）
  6. 本番中だけ: `active_on_standby` を `silent_first=True`・24時間ごとに fire
  7. 最後に必ず: `secrets.healthcheck_ping_url` があれば `notify.ping`

- [ ] **Step 1: テストを書く**（FakeRunner・FakeTransport・偽の http_get・記録するだけの send）

```python
def test_arping_exit_codes(self):                   # 0 → False、1 → True、2 → None
def test_root_readonly(self):                       # '/dev/mmcblk0p2 / ext4 ro,relatime 0 0' → True、'… rw,relatime …' → False
def test_main_down_after_three_failures_sends_once(self):  # http_get 常に False → 3回目で mention 付き1回、4回目も1回のまま
def test_main_recovery(self):                       # 3回失敗のあと成功 → 'メイン機のレジが戻りました（…）。'
def test_short_blip_no_alert(self):                 # 失敗2回 → 成功 → 送信0
def test_unchanged_for_days_is_not_a_failure(self): # LSN を変えずに時刻を進めて3日分 → pull_failing は送らない
def test_pull_failing_after_5_minutes(self):        # 'lsn' が失敗し続ける → 5分目に1回
def test_steps_isolated_and_ping_always(self):      # pull_db が例外 → prune と ping は呼ばれる
def test_active_mode_uses_local_and_skips_main(self):  # active.json あり → http_get は呼ばない・transport_for(True)・main_ip の arping も呼ぶ・active_on_standby は初回送らない
def test_version_mismatch_alert(self)
def test_storage_error(self):                       # journalctl が 'mmc0: error -110 whilst initialising SD card' → storage_error を1回
```

- [ ] **Step 2〜4:** `python3 -m unittest tests.test_probe tests.test_tick -v` で FAIL → 実装 → 全体のテストで PASS
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): 毎分の見張り（メイン機・写し取り・予備機の健康）と通知を追加"`

### Task 9: 暗証番号

**Files:** Create `deploy/standby/barstandby/pin.py` / Test `deploy/standby/tests/test_pin.py`

**Interfaces（Produces）:**
- `pin.PIN_RE = r'^[0-9]{4,8}$'`、`pin.ITERATIONS = 200_000`
- `pin.set_pin(path: Path, pin: str) -> None` — 合わなければ ValueError。`{"algo": "pbkdf2_sha256", "iterations": 200000, "salt": <16バイトの hex>, "hash": <hex>}` を 0600 で書く
- `pin.check_pin(pin_path, lock_path, attempt: str, now, *, max_failures: int, lock_minutes: int) -> str`（`'ok'|'bad'|'locked'|'not_set'`）— ロック中は照合しない。照合は `hmac.compare_digest`。失敗が `max_failures` 回たまったら `now + lock_minutes` までロックして数を0に。成功で数を0に
- `pin.locked_until(lock_path, now) -> datetime | None`

- [ ] **Step 1: テストを書く**

```python
def test_set_pin_stores_hash_only(self):        # ファイルに '4321' が無い、権限 0o600、iterations 200000
def test_rejects_bad_format(self):              # '123'・'123456789'・'abcd' → ValueError
def test_ok(self)
def test_five_failures_lock_for_five_minutes(self):  # 'bad'×5 → 6回目は正しい PIN でも 'locked'、5分後は 'ok'
def test_success_resets_failures(self):         # bad×4 → ok → bad×4 でもロックしない
def test_not_set(self)
```

- [ ] **Step 2〜4:** `python3 -m unittest tests.test_pin -v` で FAIL → 実装 → 全体のテストで PASS
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): 切り替えの暗証番号（ハッシュで保存・続けて間違えたら受け付けない）"`

### Task 10: 切り替え・起動時の復帰・待機へ戻す

**Files:** Create `deploy/standby/barstandby/failover.py` / Test `deploy/standby/tests/test_failover.py`

**Interfaces:**
- Consumes: `probe`（Task 8）、`db`（Task 7）、`snapshots.list_snapshots`（Task 3）、`AlertBook`・`messages`（Task 6）、`Config.compose_argv`
- Produces:
  - `failover.STEPS = [('safety', 'メイン機がいないことを確かめる'), ('stop_pull', '写し取りを止める'), ('restore', '最新の写しを戻す'), ('takeover_ip', 'メイン機の IP を名乗る'), ('start_app', 'レジを起動する'), ('mark_active', '本番中の印を残す'), ('notify', 'Discord に知らせる')]`
  - `failover.progress_path(cfg)`（`run_dir/'failover.json'`）、`failover.lock_path(cfg)`（`run_dir/'failover.lock'`）、`failover.read_progress(cfg) -> dict | None`
  - `failover.run_failover(cfg, *, runner, http_get, alerts, now_fn, sleep=time.sleep) -> dict`
  - `failover.run_boot(cfg, *, runner, alerts, now) -> str`（`'standby'|'restored'|'conflict'`）
  - `failover.run_demote(cfg, *, runner, alerts, now) -> None`（本番中でなければ RuntimeError）
  - 進み具合: `{"state": "running"|"done"|"failed", "started_at", "finished_at", "steps": [{"key", "label", "status": "pending"|"running"|"ok"|"failed", "at"}], "snapshot": {"name", "taken_at"}|null, "open_tables": [...], "error": <key>|null}`。各手順の前後に書く
- 手順（この順）:
  1. safety: 本番中（`active_file` がある）なら何もせず `{"error": "already_active"}` を返す。`lock_path` を `O_CREAT|O_EXCL` で作れなければ `{"error": "in_progress"}`。`arp_present(main_ip)` が False でなければ failed
  2. stop_pull: `['systemctl', 'stop', 'bar-pos-standby-tick.timer', 'bar-pos-standby-tick.service', 'bar-pos-standby-restorecheck.timer', 'bar-pos-standby-restorecheck.service']`
  3. restore: `compose_argv + ['up', '-d', 'postgres']` → `wait_ready` → 新しい順に最大3つの写しで `recreate_database(db_name)` → `restore_dump`。最初に通ったものを使い、`snapshot` と `open_tables` を記録する
  4. takeover_ip: `['ip', '-o', '-4', 'addr', 'show', 'dev', interface]` の出力に `inet {main_ip}/` が無ければ `['ip', 'addr', 'add', f'{main_ip}/{prefix_len}', 'dev', interface]`、続けて `announce_ip(main_ip)`
  5. start_app: `compose_argv + ['up', '-d', '--no-build', 'server', 'client']` → `http_get('http://127.0.0.1/api/tables')` が True になるまで2秒おき・最大120秒
  6. mark_active: `active_file` に `{"since", "snapshot_name", "snapshot_taken_at"}`、`['systemctl', 'start', 'bar-pos-standby-tick.timer', 'bar-pos-standby-restorecheck.timer']`
  7. notify: `alerts.send_now(messages.failover_done(taken_at), mention=True)`（送れなくても done）
  - 失敗したら state=failed・error=その key、`alerts.send_now(messages.failover_failed(label), mention=True)`。どの終わり方でも lock を消す（1. の拒否で作っていないときは消さない）
- run_boot: 本番中でなければ `'standby'`。本番中なら `arp_present(main_ip)` が False のときだけ IP を足して `announce_ip`・`compose_argv + ['up', '-d', '--no-build']`（`'restored'`）。True・None なら足さずに `ip_conflict('メイン機の IP')` を mention 付きで fire（`'conflict'`）
- run_demote: `compose_argv + ['stop', 'server', 'client']` → `['ip', 'addr', 'del', f'{main_ip}/{prefix_len}', 'dev', interface]` → `active_file` を `active.json.ended-<YYYYmmddTHHMMSS>` に改名 → `alerts.clear('active_on_standby', now, messages.demoted())`（写し取りは次の毎分から待機の形に戻る）

- [ ] **Step 1: テストを書く**（FakeRunner・偽の http_get・sleep は記録だけ）

```python
def test_success_runs_steps_in_order(self):
    # calls の並び: arping -D → systemctl stop → compose up -d postgres → pg_isready → DROP → CREATE → pg_restore
    #   → psql（open_tables） → ip -o -4 addr show → ip addr add → arping -U → arping -A → compose up server client → systemctl start
    # state 'done'、active.json がある、send_now が mention 付きで1回、lock が無い
def test_aborts_when_main_answers_arp(self):   # arping -D が1 → failed・error 'safety'、calls は arping だけ
def test_aborts_when_arp_unknown(self):        # 2 → failed・error 'safety'
def test_refuses_when_active(self):            # error 'already_active'、calls == []
def test_second_run_refused_while_locked(self):# lock がある → error 'in_progress'、calls == []、lock は残る
def test_restore_falls_back_to_previous(self): # 最新の pg_restore が1 → 一つ前で通る、snapshot.name は一つ前
def test_app_not_healthy_fails_and_notifies(self):  # http_get 常に False → failed・error 'start_app'・failover_failed を mention 付きで・lock 無し
def test_boot_restores_when_main_absent(self)
def test_boot_does_not_take_ip_when_main_present(self):  # arping -D が1 → 'conflict'、ip addr add を呼ばない、ip_conflict を送る
def test_demote(self)
```

- [ ] **Step 2〜4:** `python3 -m unittest tests.test_failover -v` で FAIL → 実装 → 全体のテストで PASS
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): 予備機への切り替え・再起動時の復帰・待機へ戻す処理を追加"`

### Task 11: root の受け口と切り替えページ

**Files:**
- Create: `deploy/standby/barstandby/root_helper.py`・`web.py`・`page.html`
- Create: `deploy/standby/tests/fakes/fake_root_helper.py`（実行可能。受け取った引数と標準入力をファイルに書き、決まった JSON を返す）
- Test: `deploy/standby/tests/test_root_helper.py`・`test_web.py`

**Interfaces:**
- Consumes: `pin`（Task 9）、`failover.read_progress`・`lock_path`（Task 10）、`probe`（Task 8）、`snapshots.latest`（Task 3）
- Produces:
  - `root_helper.probe(cfg, *, runner, http_get, now) -> dict`: `{"mode": "standby"|"active", "main": {"http_ok": bool, "arp_present": bool|null}, "snapshot": {"name", "taken_at"}|null, "last_pull_ok_at": iso|null, "standby_commit": str|null, "main_status": {...}|null, "failover": <進み具合>|null, "pin_locked_until": iso|null, "active": <active.json>|null}`（`last_pull_ok_at` は tick.json から。本番中はメイン機を確かめない）
  - `root_helper.request_failover(cfg, *, runner, http_get, attempt: str, now) -> dict`（`{"accepted": bool, "reason": str}`）。暗証番号の照合は `pin.check_pin(cfg.pin_file, cfg.state_dir/'pin_failures.json', attempt, now, max_failures=cfg.pin_max_failures, lock_minutes=cfg.pin_lock_minutes)`（`probe` の `pin_locked_until` も同じファイルを `pin.locked_until` で読む）。順に: 本番中→`already_active`／lock あり→`in_progress`／`check_pin` が ok 以外→`bad_pin`・`locked`・`not_set`（先に照合するので、メイン機が動いていても間違いは数える）／メイン機のレジが応答→`main_up`／ARP が True→`main_present`・None→`main_unknown`／写しが無い→`no_snapshot`／通れば `['systemctl', 'start', '--no-block', 'bar-pos-standby-failover.service']` で `ok`
  - `web.page_state(status: dict, now, stale_minutes: int) -> dict`（`{"key", "message", "button": bool, "snapshot_line": str|None, "warnings": [str], "after": dict|None}`。上の「切り替えページの文面」の表のとおり）
  - `web.make_server(cfg, host: str, port: int) -> ThreadingHTTPServer`
    - `GET /` → `page.html`。`GET /api/status` → root の `root-probe` を呼び `{"page": page_state(...), "status": ...}`。2秒以内は前の結果を返し、`root-probe` が動いている間に来た要求はその結果を待って同じものを返す（arping を同時に2つ走らせない）。`POST /api/failover` → `Content-Type: application/json` 以外は 415、本文は256バイトまで・`{"pin": "<数字>"}`、`root-failover` を呼んで PIN は標準入力だけで渡す（引数に入れない）。ほかは 404
    - root の呼び方: `cfg.web_use_sudo` なら `['sudo', '-n', str(cfg.root_helper), sub]`、でなければ `[str(cfg.root_helper), sub]`（sub は `root-probe`・`root-failover`）
    - 見出し: `Cache-Control: no-store`・`X-Frame-Options: DENY`・`Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'`
  - `page.html`: 外から何も読み込まない（フォントも）。2秒ごとに `/api/status` を読み、message・warnings・ボタンの可否・after を出す。暗証番号の欄は `inputmode="numeric" autocomplete="off"`、ボタンは `予備機に切り替える`、押した結果の reason は表の文で出す

- [ ] **Step 1: テストを書く**

```python
# page_state
def test_main_up(self)        # http_ok True → 'main_up'、button False
def test_unplug(self)         # http_ok False・arp True → 'unplug'
def test_ready(self)          # http_ok False・arp False → 'ready'、button True
def test_unknown(self)        # arp None → 'unknown'
def test_active(self)         # since 21:06 → message == '予備機で営業中です（切り替え 21:06）'、after がある
def test_running(self)        # failover.state 'running' → 'running'、button False
def test_no_snapshot(self)
def test_locked(self)         # ready でも pin_locked_until が未来 → 'locked'
def test_snapshot_line(self) # 写しが 21:05:42・now 21:08 → '最新の写し 12/10 21:05:42（2 分前・1分おきに確認中）'
def test_quiet_hours_no_stale_warning(self)  # 写しは5時間前でも last_pull_ok_at が1分前 → 写し取りの警告は出ない
def test_warnings(self)       # 版が違う・last_pull_ok_at が6分前（'写し取りが 6 分間できていません（…）'）・前回 failed
# request_failover
def test_bad_pin_counts_even_if_main_up(self)
def test_request_refused_when_in_progress(self)
def test_main_up_refused(self)
def test_ok_starts_unit_without_pin_in_argv(self)  # 最後の call が systemctl start --no-block …failover.service、どの argv にも PIN が無い
# HTTP（127.0.0.1 の空きポート・web_use_sudo=false・root_helper は fake_root_helper.py）
def test_index_has_button_and_no_external_urls(self)  # '予備機に切り替える' を含み、src/href に 'http' が無い
def test_post_requires_json(self)                     # text/plain → 415
def test_post_passes_pin_on_stdin_only(self)          # 偽物の記録: stdin == '4321\n'、argv に '4321' が無い
def test_status_cached_2s(self)                       # 1秒以内に2回 GET → 偽物の呼び出しは1回
def test_status_single_flight(self)                  # 偽物が1秒かかる間に2つ同時に GET → 偽物の呼び出しは1回、どちらも同じ結果
```

- [ ] **Step 2〜4:** `python3 -m unittest tests.test_root_helper tests.test_web -v` で FAIL → 実装 → 全体のテストで PASS
- [ ] **Step 5: 画面を見る** — 一時の設定（`web_use_sudo = false`、`root_helper` は `tests/fakes/fake_root_helper.py`。偽物は環境変数 `FAKE_PROBE_JSON` が指すファイルの JSON を返す）で、`cd deploy/standby && python3 -c` から `make_server(cfg, '127.0.0.1', 8765).serve_forever()` を動かす。JSON を `ready`・`unplug`・`active` に差し替えながら、Chrome 拡張で3つの状態のスクリーンショットを撮る（ノート PC の画面で読める文字の大きさか、ボタンの可否が分かるか）。終わったら止める
- [ ] **Step 6: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): 切り替えページと、root 側の受け口（暗証番号の照合・切り替えの開始）を追加"`

### Task 12: 店の外へのバックアップ

**Files:** Create `deploy/standby/barstandby/offsite.py` / Test `deploy/standby/tests/test_offsite.py`

**Interfaces:**
- Consumes: `Runner`、`snapshots.latest`、`AlertBook`・`messages`、`config.check_private`
- Produces: `offsite.load_env(path: Path) -> dict[str, str]`（0600 を確かめる。`KEY=VALUE` の行・`#` はコメント）、`offsite.run_offsite(cfg, *, runner, alerts, now) -> str`（`'ok'|'failed'|'no_snapshot'`）
- コマンド（固定・各 timeout 3600）: `['restic', 'backup', '--tag', 'bar-pos', '--host', 'bar-pos-standby', str(latest.path), str(cfg.uploads_dir)]` → `['restic', 'forget', '--tag', 'bar-pos', '--host', 'bar-pos-standby', '--keep-daily', '90', '--prune']`。環境は `PATH`・`HOME=/root` と env ファイルの値だけ
- 失敗で `offsite_failed`、成功で clear（`offsite_ok()`）。ログと通知に env の値を出さない。最初の `restic init` と、店の外から戻す練習は計画③

- [ ] **Step 1: テストを書く**

```python
def test_commands_and_env(self):           # 2つの argv が上のとおり、env に RESTIC_REPOSITORY と RESTIC_PASSWORD_FILE、USER など他の環境変数は無い
def test_env_file_must_be_private(self):   # 0o644 → ConfigError
def test_failure_alerts_without_secrets(self):  # backup が1 → 'failed'、送った文とログに env の値が無い
def test_no_snapshot(self)
def test_success_clears_alert(self)
```

- [ ] **Step 2〜4:** `python3 -m unittest tests.test_offsite -v` で FAIL → 実装 → 全体のテストで PASS
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): 店の外への毎日の暗号化バックアップ（restic）を追加"`

### Task 13: コマンド・systemd・sudoers・compose の上書き・オーナー向けの手順書

**Files:**
- Create: `deploy/standby/barstandby/__main__.py`、`deploy/standby/bin/bar-pos-standby`（実行可能。`sys.path.insert(0, '/usr/local/lib/bar-pos-standby')` のあと `barstandby.__main__.main()`）
- Create: `deploy/standby/systemd/bar-pos-standby-tick.service`・`.timer`、`bar-pos-standby-restorecheck.service`・`.timer`、`bar-pos-standby-offsite.service`・`.timer`、`bar-pos-standby-failover.service`、`bar-pos-standby-boot.service`、`bar-pos-standby-web.service`
- Create: `deploy/standby/sudoers/bar-pos-standby-web`、`deploy/standby/compose.standby.yml`、`deploy/standby/README.md`
- Test: `deploy/standby/tests/test_cli_and_units.py`

**Interfaces:**
- Consumes: すべて
- Produces: `python3 -m barstandby [--config PATH] <sub>`（既定 `/etc/bar-pos-standby/standby.conf`）。sub: `tick`・`restore-check`・`offsite`・`failover-run`・`boot`・`demote --yes`・`web`・`root-probe`・`root-failover`・`set-pin`・`pause <分>`・`resume`・`status`・`check-config`。ログは標準エラー（journald が受ける）
  - `root-failover` は標準入力の1行を PIN にして `request_failover` の JSON を、`root-probe` と `status` は `probe` の JSON を標準出力へ。`set-pin` は getpass で2回聞いて一致したら保存
  - `web` は `0.0.0.0` の `web_port` で待つ（店の LAN のノート PC から `http://STANDBY_IP:8080/` で開くため）
  - 通知を使うサブコマンド（`tick`・`restore-check`・`offsite`・`failover-run`・`boot`・`demote`）は、`AlertBook(cfg.state_dir/'alerts.json', send, mention=secrets.discord_mention)` を作る。`send` は Webhook があれば `notify.send_discord(url, msg)`、無ければ何も送らず False（ログに「通知先が未設定」とだけ出す）。`pause`・`resume` も同じファイルを使う
  - `check-config` は項目ごとに `OK`／`NG（理由）` だけを出し（値は出さない）、NG があれば終了コード1。項目: 設定ファイル・秘密ファイルの権限・Discord・見張りサービス・暗証番号・店の外のバックアップの設定・SSH の鍵・メイン機のホスト鍵
- ユニット（固定値）:
  - tick: timer `OnCalendar=*-*-* *:*:00`・`AccuracySec=1s`／service `Type=oneshot`・`ExecStart=/usr/local/sbin/bar-pos-standby tick`・`TimeoutStartSec=55`
  - restorecheck: timer `OnCalendar=*-*-* *:30:00`／service `ExecStart=… restore-check`・`TimeoutStartSec=900`
  - offsite: timer `OnCalendar=*-*-* 07:30:00`・`Persistent=true`／service `ExecStart=… offsite`・`TimeoutStartSec=3600`
  - failover: `Type=oneshot`・`ExecStart=… failover-run`・`TimeoutStartSec=600`
  - boot: `Type=oneshot`・`After=network-online.target docker.service`・`Wants=network-online.target`・`ExecStart=… boot`・`[Install] WantedBy=multi-user.target`
  - web: `User=barstandby`・`Group=barstandby`・`ExecStart=… web`・`Restart=always`・`RestartSec=2`。`NoNewPrivileges` は付けない（sudo が動かなくなる）
  - sudoers（コメント以外は1行）: `barstandby ALL=(root) NOPASSWD: /usr/local/sbin/bar-pos-standby root-probe, /usr/local/sbin/bar-pos-standby root-failover`
  - `compose.standby.yml`: server の `/app/uploads` と client の `/usr/share/nginx/html/uploads` を、`/var/lib/bar-pos-standby/uploads` のバインドに差し替える（compose は同じコンテナ内の道の volumes を上書きで置き換える。この道を変えるときは `data_dir` も合わせる、とコメントに書く）
- `README.md` の節（オーナー向け）: 1 何をしているか（図）／2 置き場所と権限／3 通知の一覧（上の表）／4 通知を一時停止する（`sudo bar-pos-standby pause 60`・`resume`。デプロイの前に）／5 状態を見る（`status`・`check-config`）／6 世代から戻す（誤操作の前へ。`/var/lib/bar-pos-standby/snapshots/` から選んでメイン機へ写し、`pg_restore`。デプロイ条件に従う）／7 店の外のバックアップから戻す（`restic snapshots`・`restic restore`）／8 メイン機へ戻す（spec §9 の流れと `demote --yes`。メイン機を作り直したときは予備機の `known_hosts` を新しいホスト鍵に直す＝直さないと写し取りが止まって通知が出る。切り替え中は開発機から `fetch-prod-snapshot.sh` を流さない＝`MAIN_IP` のホスト鍵が違って止まる）。予備機の作り方・デプロイ手順への追記・スタッフ向けの紙は計画③

- [ ] **Step 1: テストを書く**

```python
def test_units_call_known_subcommands(self):  # すべての ExecStart が '/usr/local/sbin/bar-pos-standby <sub>' で、sub は CLI にあるもの
def test_timer_schedules(self):               # tick '*-*-* *:*:00'・restorecheck '*-*-* *:30:00'・offsite '*-*-* 07:30:00'
def test_web_unit_user_and_no_nonewprivileges(self)
def test_sudoers_single_line(self)
def test_cli_help_for_every_subcommand(self): # python3 -m barstandby <sub> --help の終了コードが0
def test_check_config_hides_values(self):     # 秘密に 'SECRETTOKEN' → 出力に無い。そろっていれば終了コード0、Webhook が空なら1
```

- [ ] **Step 2〜4:** `python3 -m unittest tests.test_cli_and_units -v` で FAIL → 実装 → `cd deploy/standby && python3 -m unittest discover -s tests -t . -v` で全体が PASS（結合試験は skip と出る）
- [ ] **Step 5: Commit** — `git add deploy/standby` / `git commit -m "feat(standby): コマンド・systemd ユニット・sudoers・オーナー向けの手順書を追加"`

## 計画③に回すこと（店で事実がそろってから書く）

- 予備機の準備（Ubuntu 24.04・時刻帯と NTP・Docker・リポジトリ・メイン機と同じイメージ・postgres の版）、`barstandby` ユーザー、ファイルの配置、ユニットの有効化、`set-pin`、秘密の入力（ユーザー自身）、既存の `bar-pos-healwatch` を予備機にも入れる（spec §6「healwatch と同じ見張りも動かす」）
- 予備機の上で、全テストを Python 3.12 で流す。arping の終了コード・`ip`・systemd・sudo・compose の上書きの効き方（`docker inspect` の Mounts）を確かめ、ダミーのデータで写し取りから切り替えまでを通す
- `STANDBY_IP` の選定（メイン機の設定を読むのは了承のうえ）と、IP の引き継ぎで端末が乗り換えるかの試験（spec §12）
- メイン機への写し出しの受け口の設置（承認・デプロイ条件）、`pg_dump` の所要時間と写しの大きさの計測、営業中と休みの日に写しが何分おきにできるか（SD カードへの書き込み量の見積り。サーバの定期処理は暴落の終了確認の読み取りだけで、空いている時間は DB に書き込まない見込み）、本番データへの接続
- Healthchecks（周期1分・猶予）と Discord の設定、restic の保存先と `restic init`、店の外から戻す練習
- 予備機の作り直し方・デプロイ手順（`deploy/README.md`）への予備機の追記・スタッフ向けの紙の手順書・機械のラベル・ノート PC のショートカット
- 計画①の画面の変更のデプロイと、本番での切り替えの練習
