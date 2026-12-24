import csv
import json
import re
import time
from datetime import datetime
from pathlib import Path
import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).resolve().parent
STATE = BASE / "state.json"
CHANNELS = ["radarrussiia", "kupolrussia", "locatorru"]
# Угроза держится до отбоя. Страховка: если отбой не пришёл, снимаем через 12 ч.
TTL = 12 * 60 * 60 * 1000
SMOKE_TTL = 15 * 60 * 1000
P = {"missile": 3, "uav": 2, "balloon": 1}
KIND_BY_P = {v: k for k, v in P.items()}

ACTIVE = (
    r"опасност|(?<![а-я])тревог[аиу](?![а-я])|"
    r"(?<![а-я])угроз[аеу]|(?<![а-я])угрозы\s+(?:бпла|атак|ракет|дрон|мвш|падени|удар)|"
    r"внимани[еяю]\s+(?:по\s+)?(?:бпла|дрон|фпв|реактив|ракет|мвш|шар|воздуш|трасс)|"
    r"налет|атак|(?<![а-я])(?:пуск(?:и|ов|а|ом|е)?|запуск\s+(?:бпла|дрон|ракет))(?![а-я])|"
    r"(?<![а-я])(?:летит|летят|пролет|движет|направлен|угрожа|взрыв|работает пво|"
    r"фиксац|зафиксирован|обнаружен|сохраняет|продолжает|ударн)|"
    r"(?<![а-я])курс(?:ом|а)?(?![а-я])|активност\w*\s+(?:бпла|дрон|ракет|авиац)"
)
NEGATED = (
    r"(?:опасност|угроз|тревог|движени|активност)\S*\s+"
    r"(?:(?:по|в|от|на|никакой|никаких|по-прежнему|сейчас|уже|пока|бпла|ракет\S*|атак\S*|фпв|дрон\S*|мвш|самолетного|типа|государственной|границы)\s+){0,6}"
    r"(?:[-–—]\s*)?(?:нет|отсутству|не\s+наблюда)(?![а-я])|"
    r"(?<![а-я])(?:нет|без)\s+(?:никакой\s+|никаких\s+)?(?:опасност|угроз|тревог)|"
    r"не\s+(?:подтвердил|зафиксирован|обнаружен|наблюда)|"
    r"небо\s+чист"
)
CLEAR = (
    r"(?<![а-я])отбой(?![а-я]|\s+не\b)|"
    r"ложн\S*\s+(?:тревог|угроз|опасност)|(?:тревог|угроз|опасност)\S*\s+ложн|"
    r"(?:опасност|угроз|тревог)\S*[^.\n]{0,40}(?:снят|отмен|миновал)|"
    r"(?:снят|отмен|миновал|прекращен)\S*[^.\n]{0,40}(?:опасност|угроз|тревог)"
)
GLOBAL_CLEAR = r"ранее\s+объявлен\w*\s+регион|во\s+всех\s+регион|по\s+всем\s+регион|(?<![а-я])везде(?![а-я])"
HARD_SUMMARY = (
    r"за ночь|за сутки|за прошедш|итог\S*\s+за|всего\s+(?:сбит|уничтож|перехвач)|"
    r"(?:уничтож\w*|сбит\w*|перехвач\w*)\s+\d+\s+(?:бпла|вражеск|украинск|ракет|беспилот)"
)
SEA_SUMMARY = r"над морем|в море|над акватори|акватор|черн\w* мор|азов\w* мор"
NON_ALERT = (
    r"вербов|шантаж|уголовн\S*\s+ответственност|памятк|"
    r"(?<![а-я])(?:учени[яй]|трениров|учебн\S*\s+тревог)|"
    r"проверк\S*\s+систем\S*\s+оповещен|"
    r"(?:в\s+)?случае\s+(?:опасности|угрозы|тревоги)\s+(?:сообщ|уведом|предупред)|"
    r"об\s+опасности\s+сообщ|если\s+прозвуч"
)
SHOT = r"(?<![а-я])(?:сбит|сбили|сбита|сбиты|уничтожен|перехват)"
ONGOING_ALERT = r"опасност|(?<![а-я])тревог[аиу](?![а-я])|(?<![а-я])угроз[аеу]|внимани|сохраняет|продолжает|еще\s+(?:летит|летят|пролет)|новые\s+(?:цели|бпла)"
ORIGIN_PREFIX = re.compile(
    r"(?:(?<![а-я])от|со\s+стороны|покинул[аио]?|ушл[аи]\s+из|вышл[аи]\s+из)\s+(?:г\.?\s*|республик[аеиу]\s+)?$"
)
INVISIBLE = re.compile(r"[\u200b-\u200f\u2060-\u206f\ufeff]")
PROMO_LINE = re.compile(
    r"радар по всей россии|локатор россии|подписаться на канал|"
    r"наш канал|резервный канал|ссылка в шапке|обход\S*\s+блокиров|"
    r"^\s*(?:https?://|t\.me/|max\.ru/)\S*\s*$|^\s*\W*\s*@\w+\s*$",
    re.I,
)
TRAILING_MENTION = re.compile(r"\s*[-–—|]?\s*@\w+\s*$")
CLAUSE_SPLIT = re.compile(
    r"[.;!\n]+|,\s*(?=(?:но|однако|при\s+этом|а)?\s*(?:отбой|опасност|угроз|тревог|внимани|ракет))|\s+(?:но|однако|при\s+этом)\s+"
)
ANAPHORIC = re.compile(r"(?<![а-я])(?:указанн\w+|этих|тех\s+же|данн\w+)\s+(?:город|район|регион|населен)")

REGIONS = []
with open(BASE / "regions.csv", encoding="utf-8") as f:
    for code, name, x, y, *stem in csv.reader(f):
        pat = stem[0] if stem and stem[0] else name.split()[0].lower()[:-2]
        REGIONS.append((code, re.compile(pat, re.I)))


def _clean_text(el):
    for br in el.find_all("br"):
        br.replace_with("\n")
    lines = []
    for raw in el.get_text().splitlines():
        line = INVISIBLE.sub("", raw).strip()
        if not line:
            lines.append("")
            continue
        if PROMO_LINE.search(line):
            continue
        line = TRAILING_MENTION.sub("", line).strip()
        if line:
            lines.append(line)
    # Сохраняем пустые строки как разделители абзацев, убирая лишние по краям
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def normalize(text):
    return INVISIBLE.sub("", text).lower().replace("ё", "е")


def match_regions(low, exclude_origin=False):
    found = []
    for code, rx in REGIONS:
        for m in rx.finditer(low):
            if exclude_origin:
                line_start = low.rfind("\n", 0, m.start()) + 1
                if ORIGIN_PREFIX.search(low[line_start:m.start()]):
                    continue
            found.append(code)
            break
    return found


def _clear_kinds(clause):
    kinds = set()
    if re.search(r"ракет|баллист", clause):
        kinds.add("missile")
    if re.search(r"бпла|дрон|фпв|реактив", clause):
        kinds.add("uav")
    if re.search(r"мвш|воздушн\S*\s+шар", clause):
        kinds.add("balloon")
    return kinds


def _active_kind(clause):
    if re.search(r"ракет|баллист", clause):
        return "missile"
    if re.search(r"мвш|воздушн\S*\s+шар", clause):
        return "balloon"
    return "uav"


def detect_actions(low):
    """Разбирает нормализованный блок текста и возвращает список действий:
    ('clear', set_of_kinds_or_empty), ('active', kind), ('shot', None).
    """
    if re.search(HARD_SUMMARY, low) or re.search(NON_ALERT, low):
        return []
    if re.search(SEA_SUMMARY, low) and (
        re.search(SHOT, low) or not re.search(ONGOING_ALERT, low)
    ) and not re.search(r"отбой|(?<![а-я])(?:опасност|тревог|угроз)|внимани", low):
        return []

    actions = []
    for raw_cl in CLAUSE_SPLIT.split(low):
        cl = raw_cl.strip()
        if not cl:
            continue
        if re.search(CLEAR, cl):
            actions.append(("clear", _clear_kinds(cl)))
            continue
        if re.search(NEGATED, cl):
            continue
        if re.search(SHOT, cl):
            actions.append(("shot", None))
            if not re.search(ONGOING_ALERT, cl):
                continue
        if re.search(ACTIVE, cl):
            actions.append(("active", _active_kind(cl)))

    # Если в одном блоке есть и общий "отбой" (без типа), и продолжающаяся угроза
    # ("Отбой. Опасность по БПЛА сохраняется"), общий отбой снимает только прочие типы.
    active_kinds = {arg for op, arg in actions if op == "active"}
    if active_kinds:
        all_kinds = set(P)
        normalized = []
        for op, arg in actions:
            if op == "clear" and not arg:
                rem = all_kinds - active_kinds
                if rem:
                    normalized.append(("clear", rem))
            else:
                normalized.append((op, arg))
        return normalized
    return actions


def detect(low):
    """Упрощённый классификатор одного блока для совместимости."""
    actions = detect_actions(low)
    for op, arg in actions:
        if op == "active":
            return arg
    for op, _ in actions:
        if op == "clear":
            return "clear"
    for op, _ in actions:
        if op == "shot":
            return "shot"
    return None


def fetch(ch):
    r = requests.get(
        f"https://t.me/s/{ch}",
        timeout=20,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for m in soup.select(".tgme_widget_message"):
        # Берём текст самого поста (.js-message_text), не путая его с цитатой ответа (.js-message_reply_text).
        t = m.select_one(".tgme_widget_message_text.js-message_text")
        if not t:
            for cand in m.select(".tgme_widget_message_text"):
                if not cand.find_parent(class_="tgme_widget_message_reply"):
                    t = cand
                    break
        tm = m.select_one(".tgme_widget_message_date time")
        post = m.get("data-post")
        if not (t and tm and tm.get("datetime") and post):
            continue
        reply_el = m.select_one(".tgme_widget_message_reply .tgme_widget_message_text")
        reply_text = _clean_text(reply_el) if reply_el else ""
        ts = datetime.fromisoformat(tm["datetime"]).timestamp()
        mid = int(post.split("/")[1])
        out.append((mid, ts, ch, _clean_text(t), reply_text))
    return out


def _split_subblocks(block):
    lines = [l.strip() for l in block.splitlines() if l.strip()]
    if not lines:
        return []
    # Если внутри одного абзаца несколько строк независимо содержат и регион, и статус,
    # разбираем их раздельно, чтобы отбой в одной строке не затронул тревогу в другой.
    independent = sum(
        1 for l in lines
        if match_regions(normalize(l)) and detect_actions(normalize(l))
    )
    if independent >= 2:
        return [[l] for l in lines]
    return [lines]


def _sync_state(alerts, state):
    state.clear()
    for code, by_lvl in list(alerts.items()):
        if not by_lvl:
            del alerts[code]
            continue
        best_lvl = max(by_lvl, key=lambda k: (int(k), by_lvl[k]["ts"]))
        entry = by_lvl[best_lvl]
        state[code] = {
            "p": int(best_lvl),
            "ts": entry["ts"],
            "src": entry["src"],
            "text": entry["text"],
        }


def apply(state, shots, ts, ch, text, now, alerts=None, reply_text=""):
    if now - ts * 1000 > TTL:
        return
    if alerts is None:
        alerts = {
            c: {str(v["p"]): dict(v)}
            for c, v in state.items()
            if isinstance(v, dict) and "p" in v
        }

    reply_regs = match_regions(normalize(reply_text)) if reply_text else []

    for block in re.split(r"\n\s*\n", text):
        for lines in _split_subblocks(block):
            low = normalize("\n".join(lines))
            actions = detect_actions(low)
            if not actions:
                continue

            clear_regs = match_regions(low, exclude_origin=False)
            active_regs = match_regions(low, exclude_origin=True)
            is_global_clear = bool(re.search(GLOBAL_CLEAR, low))
            if not clear_regs and not is_global_clear and reply_regs:
                if any(op == "clear" for op, _ in actions) or ANAPHORIC.search(low):
                    clear_regs = reply_regs
                    active_regs = reply_regs

            for op, arg in actions:
                if op == "shot":
                    if now - ts * 1000 <= SMOKE_TTL:
                        for code in clear_regs:
                            shots[code] = max(shots.get(code, 0), ts * 1000)
                elif op == "clear":
                    target_lvls = {str(P[k]) for k in arg} if arg else set(map(str, P.values()))
                    targets = list(alerts) if (not clear_regs and is_global_clear) else clear_regs
                    for code in targets:
                        by_lvl = alerts.get(code)
                        if not by_lvl:
                            continue
                        for lvl_key in target_lvls:
                            by_lvl.pop(lvl_key, None)
                        if not by_lvl:
                            alerts.pop(code, None)
                elif op == "active":
                    lvl_key = str(P[arg])
                    entry = {
                        "p": P[arg],
                        "ts": ts * 1000,
                        "src": "@" + ch,
                        "text": " · ".join(lines),
                    }
                    for code in active_regs:
                        alerts.setdefault(code, {})[lvl_key] = entry

    _sync_state(alerts, state)


def main():
    data = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    state = data.get("state", {})
    alerts = data.get("alerts")
    if alerts is None:
        alerts = {
            c: {str(v["p"]): dict(v)}
            for c, v in state.items()
            if isinstance(v, dict) and "p" in v
        }
    seen = data.get("seen", {})
    shots = data.get("shots", {})
    now = time.time() * 1000

    new = []
    ok_channels = 0
    for ch in CHANNELS:
        try:
            posts = fetch(ch)
            ok_channels += 1
            last_seen = seen.get(ch, 0)
            for mid, ts, c, text, reply_text in posts:
                if mid > last_seen:
                    seen[ch] = max(seen.get(ch, 0), mid)
                    new.append((ts, mid, c, text, reply_text))
        except Exception as e:
            print("ошибка", ch, e)

    for ts, mid, c, text, reply_text in sorted(new):
        apply(state, shots, ts, c, text, now, alerts=alerts, reply_text=reply_text)

    for code in list(alerts):
        for lvl_key in list(alerts[code]):
            if now - alerts[code][lvl_key]["ts"] > TTL:
                del alerts[code][lvl_key]
        if not alerts[code]:
            del alerts[code]
    _sync_state(alerts, state)

    for code in list(shots):
        if now - shots[code] > SMOKE_TTL:
            del shots[code]

    updated = int(now) if ok_channels > 0 else data.get("updated", int(now))
    STATE.write_text(
        json.dumps(
            {
                "updated": updated,
                "state": state,
                "alerts": alerts,
                "seen": seen,
                "shots": shots,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print("новых постов:", len(new), "активных регионов:", len(state), "дымов:", len(shots))


if __name__ == "__main__":
    main()
