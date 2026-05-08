import requests
import json
from datetime import datetime, timezone
import time

# ==============================
# CONFIG
# ==============================

AIRTABLE_TOKEN = "patMhjMqmVkMf0Gpc.b42cc2035d97a186f37b0c8b0b96c008966e7fb3f9008c44771486d7721eaf85"
BASE_ID = "apphLcvA4OO7gKjl9"
THREAD_TABLE = "Slack Thread Trails 2 copy copy"
KAM_TABLE = "Company Report ATS"
KAM_VIEW = "Grid view copy copy"

AIRTABLE_HEADERS = {
    "Authorization": f"Bearer {AIRTABLE_TOKEN}",
    "Content-Type": "application/json"
}

# Fixed Weekday Scheduler Slack IDs (always treated as Weekday Scheduler)
FIXED_WEEKDAY_IDS = {
    "U04BYTQ53H7",
    "U02PD7Q9FJL",
    "U02KV2KHMGB",
    "U05H74PV94H",
    "U0178KXSXKQ",
    "U0170KLTJ07",
    "U0AMSJZ5C0P",  # bot
}

# ==============================
# FETCH KAM POC MAP: channelId → { slack_id }
# ==============================

def fetch_kam_poc_map():
    """Returns dict: { channel_id: { 'slack_id': str } }"""
    kam_map = {}
    offset = None
    url = f"https://api.airtable.com/v0/{BASE_ID}/{KAM_TABLE}"

    print("Fetching KAM POC map from Airtable...")

    while True:
        params = {"view": KAM_VIEW, "pageSize": 100}
        if offset:
            params["offset"] = offset

        res = requests.get(url, headers=AIRTABLE_HEADERS, params=params)
        data = res.json()

        if "records" not in data:
            print("KAM table fetch error:", data)
            break

        for record in data["records"]:
            fields = record.get("fields", {})

            channel_val = fields.get("Slack Channel ID (from companyMapperViaUid)", [])
            kam_val     = fields.get("KAM Slack (from companyMapperViaUid)", [])

            if isinstance(channel_val, str):
                channel_val = [channel_val]
            if isinstance(kam_val, str):
                kam_val = [kam_val]

            if not channel_val or not kam_val:
                continue

            kam_slack_id = kam_val[0].strip() if kam_val else None
            if not kam_slack_id:
                continue

            for ch_id in channel_val:
                ch_id = ch_id.strip()
                if ch_id:
                    kam_map[ch_id] = {"slack_id": kam_slack_id}
                    print(f"  Mapped channel {ch_id} → KAM {kam_slack_id}")

        offset = data.get("offset")
        if not offset:
            break

    print(f"KAM POC map loaded: {len(kam_map)} channels.\n")
    return kam_map


# ==============================
# FETCH ALL UNIQUE CHANNEL IDs FROM THREAD TABLE
# ==============================

def fetch_all_channel_ids():
    channel_ids = set()
    offset = None
    url = f"https://api.airtable.com/v0/{BASE_ID}/{THREAD_TABLE}"

    while True:
        params = {"fields[]": ["channelId"], "pageSize": 100}
        if offset:
            params["offset"] = offset

        res = requests.get(url, headers=AIRTABLE_HEADERS, params=params)
        data = res.json()

        if "records" not in data:
            print("Thread table fetch error:", data)
            break

        for record in data["records"]:
            ch = record.get("fields", {}).get("channelId", "")
            if ch:
                channel_ids.add(ch.strip())

        offset = data.get("offset")
        if not offset:
            break

    print(f"Found {len(channel_ids)} unique channels in thread table.")
    return channel_ids


# ==============================
# FETCH ALL RECORDS FOR A SPECIFIC CHANNEL
# ==============================

def fetch_records_for_channel(channel_id):
    records = []
    offset = None
    url = f"https://api.airtable.com/v0/{BASE_ID}/{THREAD_TABLE}"

    while True:
        params = {
            "filterByFormula": f"AND({{channelId}}='{channel_id}', NOT({{check}}=TRUE()))",
            "pageSize": 100
        }
        if offset:
            params["offset"] = offset

        res = requests.get(url, headers=AIRTABLE_HEADERS, params=params)
        data = res.json()

        if "records" not in data:
            print(f"  Fetch error for channel {channel_id}:", data)
            break

        records.extend(data["records"])
        offset = data.get("offset")
        if not offset:
            break

    return records


# ==============================
# PARSE DATETIME
# ==============================

def parse_dt(dt_str):
    return datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S UTC")


# ==============================
# REACTION HELPERS
# ==============================

def any_weekday_reacted(event, weekday_ids):
    """Did ANY weekday person (KAM or Scheduler) react to this message?"""
    for r in event.get("reactions", []):
        if r.get("reactedById") in weekday_ids:
            return True
    return False

def kam_reacted(event, kam_slack_id):
    """Did KAM POC specifically react to this message?"""
    for r in event.get("reactions", []):
        if r.get("reactedById") == kam_slack_id:
            return True
    return False

def scheduler_reacted(event, scheduler_ids):
    """Did any Scheduler specifically react to this message?"""
    for r in event.get("reactions", []):
        if r.get("reactedById") in scheduler_ids:
            return True
    return False


# ==============================
# EXTRACT KAM NAME FROM PARTICIPANTS
#
# Strategy:
#   1. Parse fullThreadTrail to build a map of { slack_id → senderName }
#   2. Look up the KAM's slack_id in that map to get their display name
#   3. Check if that name appears in the participants field of the record
#   4. If yes → return the name; otherwise → return None
# ==============================

def extract_kam_name_from_participants(record_fields, kam_slack_id):
    """
    Returns the KAM POC's display name if found in the participants field,
    otherwise returns None.
    """
    participants_raw = record_fields.get("participants", "")
    thread_trail_raw = record_fields.get("fullThreadTrail", "")

    if not participants_raw or not thread_trail_raw or not kam_slack_id:
        return None

    # Build slack_id → name map from fullThreadTrail
    try:
        trail = json.loads(thread_trail_raw)
    except Exception:
        return None

    id_to_name = {}
    for msg in trail:
        sid  = msg.get("senderId", "").strip()
        # Try common field names for sender display name
        name = (
            msg.get("senderName")
            or msg.get("sender_name")
            or msg.get("userName")
            or msg.get("user_name")
            or msg.get("name")
            or ""
        )
        name = name.strip()
        if sid and name and sid not in id_to_name:
            id_to_name[sid] = name

    kam_name = id_to_name.get(kam_slack_id)
    if not kam_name:
        return None

    # Check if the name appears in the participants field
    # participants may be a comma/newline-separated string or a list
    if isinstance(participants_raw, list):
        participants_list = [p.strip() for p in participants_raw]
    else:
        # Split by comma, newline, or semicolon
        import re
        participants_list = [p.strip() for p in re.split(r"[,\n;]+", participants_raw)]

    # Case-insensitive match
    kam_name_lower = kam_name.lower()
    for participant in participants_list:
        if participant.lower() == kam_name_lower:
            return participant  # Return the exact string from participants

    # Partial match fallback: check if kam_name is a substring of any participant
    for participant in participants_list:
        if kam_name_lower in participant.lower() or participant.lower() in kam_name_lower:
            return participant

    return None


# ==============================
# CORE TAT CALCULATION
#
# Three TATs per thread:
#
# KAM TAT      — company's first unacknowledged msg in burst → KAM POC reply/reaction
#                but ONLY if no Scheduler already replied/reacted to that same msg first
#
# Scheduler TAT — company's first unacknowledged msg in burst → Scheduler reply/reaction
#                 but ONLY if no KAM already replied/reacted to that same msg first
#
# Weekday TAT  — company's first unacknowledged msg in burst → whoever on weekday
#                side (KAM or Scheduler) replied/reacted first
#
# Burst rule:
#   Walk through burst messages one by one.
#   TAT start = first message in burst that has NO reaction from any weekday person.
#   If all messages in burst are already reacted to → skip burst.
#
# Flag (CHANGED):
#   Instead of a boolean, now returns a float (hours) representing how long
#   the last unresponded company message has been waiting:
#       flag_hours = (current UTC time - last trailing company message time) in hours
#   Returns None if there are no trailing unreplied company messages.
# ==============================

def calculate_tat(record_fields, kam_slack_id, scheduler_ids, all_weekday_ids):
    """
    Returns dict with:
        kamTAT        → avg TAT minutes for KAM POC pairs (or None)
        schedulerTAT  → avg TAT minutes for Scheduler pairs (or None)
        weekdayTAT    → avg TAT minutes for any weekday reply pairs (or None)
        flagHours     → hours since last unresponded company message (or None)
        breakdowns    → detailed pair lists for each TAT type
    """
    thread_trail_raw = record_fields.get("fullThreadTrail", "")
    if not thread_trail_raw:
        return None

    try:
        trail = json.loads(thread_trail_raw)
    except Exception as e:
        print(f"    JSON parse error: {e}")
        return None

    # ── Build events list ──────────────────────────────────────────────────────
    events = []
    for msg in trail:
        sender_id = msg.get("senderId", "")
        dt_str    = msg.get("datetime", "")
        idx       = msg.get("index")
        reactions = msg.get("reactions", [])

        if not sender_id or not dt_str:
            continue

        try:
            dt = parse_dt(dt_str)
        except Exception:
            continue

        role = "weekday" if sender_id in all_weekday_ids else "company"
        events.append({
            "role":      role,
            "sender_id": sender_id,
            "dt":        dt,
            "index":     idx,
            "reactions": reactions
        })

    if not events:
        return None

    # ── Accumulate TAT pairs ───────────────────────────────────────────────────
    kam_pairs       = []   # KAM TAT pairs
    scheduler_pairs = []   # Scheduler TAT pairs
    weekday_pairs   = []   # Weekday TAT pairs (any weekday)

    i = 0
    while i < len(events):

        # Skip weekday messages at top level
        if events[i]["role"] != "company":
            i += 1
            continue

        # ── Collect consecutive company messages = one burst ──────────────────
        burst = []
        while i < len(events) and events[i]["role"] == "company":
            burst.append(events[i])
            i += 1
        # i now points to first weekday event after burst (or end of events)

        # ── Find first unacknowledged message in burst ─────────────────────────
        weekday_anchor   = None
        kam_anchor       = None
        scheduler_anchor = None

        for msg in burst:
            if weekday_anchor is None and not any_weekday_reacted(msg, all_weekday_ids):
                weekday_anchor = msg
            if kam_anchor is None and not kam_reacted(msg, kam_slack_id):
                kam_anchor = msg
            if scheduler_anchor is None and not scheduler_reacted(msg, scheduler_ids):
                scheduler_anchor = msg

        # If all burst messages are fully covered by reactions → skip burst
        if weekday_anchor is None and kam_anchor is None and scheduler_anchor is None:
            print(f"    ⏭  Burst fully reacted — skipping")
            continue

        # ── Scan forward for replies after the burst ───────────────────────────
        first_kam_reply       = None
        first_scheduler_reply = None
        first_weekday_reply   = None

        j = i
        while j < len(events):
            ev = events[j]

            if ev["role"] == "company":
                break

            if first_weekday_reply is None:
                first_weekday_reply = ev

            if first_kam_reply is None and ev["sender_id"] == kam_slack_id:
                first_kam_reply = ev

            if first_scheduler_reply is None and ev["sender_id"] in scheduler_ids:
                first_scheduler_reply = ev

            j += 1

        # ── Check reactions on burst messages as "replies" ─────────────────────
        kam_reacted_msg       = None
        scheduler_reacted_msg = None

        for msg in burst:
            if kam_reacted_msg is None and kam_reacted(msg, kam_slack_id):
                kam_reacted_msg = msg
            if scheduler_reacted_msg is None and scheduler_reacted(msg, scheduler_ids):
                scheduler_reacted_msg = msg

        # ── Resolve "effective first reply" per person ─────────────────────────
        def effective_reply(reacted_msg, text_reply):
            """Return the earlier effective reply event (or None)."""
            if reacted_msg is None and text_reply is None:
                return None, None
            if reacted_msg is None:
                return text_reply, "text"
            if text_reply is None:
                return reacted_msg, "reaction"
            if reacted_msg["dt"] <= text_reply["dt"]:
                return reacted_msg, "reaction"
            return text_reply, "text"

        eff_kam_reply,       eff_kam_type       = effective_reply(kam_reacted_msg,       first_kam_reply)
        eff_scheduler_reply, eff_scheduler_type = effective_reply(scheduler_reacted_msg, first_scheduler_reply)

        if eff_kam_reply is None and eff_scheduler_reply is None:
            eff_weekday_reply = None
        elif eff_kam_reply is None:
            eff_weekday_reply = eff_scheduler_reply
        elif eff_scheduler_reply is None:
            eff_weekday_reply = eff_kam_reply
        else:
            eff_weekday_reply = eff_kam_reply if eff_kam_reply["dt"] <= eff_scheduler_reply["dt"] else eff_scheduler_reply

        # ── Build Weekday TAT pair ─────────────────────────────────────────────
        if weekday_anchor and eff_weekday_reply:
            tat_min = max(0, (eff_weekday_reply["dt"] - weekday_anchor["dt"]).total_seconds() / 60.0)
            weekday_pairs.append({
                "companyMsgIndex":    weekday_anchor["index"],
                "companyMsgTime":     weekday_anchor["dt"].strftime("%Y-%m-%d %H:%M:%S UTC"),
                "burstSize":          len(burst),
                "weekdayRespIndex":   eff_weekday_reply["index"],
                "weekdayRespTime":    eff_weekday_reply["dt"].strftime("%Y-%m-%d %H:%M:%S UTC"),
                "weekdayResponderId": eff_weekday_reply["sender_id"],
                "tatMinutes":         round(tat_min, 2)
            })
            print(f"    Weekday TAT pair: msg#{weekday_anchor['index']} → resp#{eff_weekday_reply['index']} = {round(tat_min,2)} min")

        # ── Build KAM TAT pair ─────────────────────────────────────────────────
        if kam_anchor and eff_kam_reply:
            scheduler_handled_kam_anchor = False
            if eff_scheduler_reply is not None:
                if eff_scheduler_reply["dt"] <= eff_kam_reply["dt"]:
                    scheduler_handled_kam_anchor = True

            if not scheduler_handled_kam_anchor:
                tat_min = max(0, (eff_kam_reply["dt"] - kam_anchor["dt"]).total_seconds() / 60.0)
                kam_pairs.append({
                    "companyMsgIndex": kam_anchor["index"],
                    "companyMsgTime":  kam_anchor["dt"].strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "burstSize":       len(burst),
                    "kamRespIndex":    eff_kam_reply["index"],
                    "kamRespTime":     eff_kam_reply["dt"].strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "replyType":       eff_kam_type,
                    "tatMinutes":      round(tat_min, 2)
                })
                print(f"    KAM TAT pair: msg#{kam_anchor['index']} → resp#{eff_kam_reply['index']} ({eff_kam_type}) = {round(tat_min,2)} min")
            else:
                print(f"    ⏭  KAM TAT skipped for msg#{kam_anchor['index']} — Scheduler already replied first")

        # ── Build Scheduler TAT pair ───────────────────────────────────────────
        if scheduler_anchor and eff_scheduler_reply:
            kam_handled_scheduler_anchor = False
            if eff_kam_reply is not None:
                if eff_kam_reply["dt"] <= eff_scheduler_reply["dt"]:
                    kam_handled_scheduler_anchor = True

            if not kam_handled_scheduler_anchor:
                tat_min = max(0, (eff_scheduler_reply["dt"] - scheduler_anchor["dt"]).total_seconds() / 60.0)
                scheduler_pairs.append({
                    "companyMsgIndex":    scheduler_anchor["index"],
                    "companyMsgTime":     scheduler_anchor["dt"].strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "burstSize":          len(burst),
                    "schedulerRespIndex": eff_scheduler_reply["index"],
                    "schedulerRespTime":  eff_scheduler_reply["dt"].strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "replyType":          eff_scheduler_type,
                    "tatMinutes":         round(tat_min, 2)
                })
                print(f"    Scheduler TAT pair: msg#{scheduler_anchor['index']} → resp#{eff_scheduler_reply['index']} ({eff_scheduler_type}) = {round(tat_min,2)} min")
            else:
                print(f"    ⏭  Scheduler TAT skipped for msg#{scheduler_anchor['index']} — KAM already replied first")

        i = j

    # ── FLAG → Hours unresponded (CHANGED from boolean) ───────────────────────
    # If the final run of messages in the thread are from the company side
    # AND none of them have a weekday reaction, calculate how many hours
    # have passed since the FIRST message of that trailing burst.
    # Returns None if no unreplied trailing messages exist.
    flag_hours = None
    if events:
        trailing_company = []
        k = len(events) - 1
        while k >= 0 and events[k]["role"] == "company":
            trailing_company.append(events[k])
            k -= 1

        if trailing_company:
            any_acknowledged = any(
                any_weekday_reacted(msg, all_weekday_ids)
                for msg in trailing_company
            )
            if not any_acknowledged:
                # Use the FIRST (oldest) trailing company message as the start time
                # trailing_company is built in reverse order, so last element = oldest
                oldest_trailing_msg = trailing_company[-1]
                now_utc = datetime.utcnow()
                hours_waiting = (now_utc - oldest_trailing_msg["dt"]).total_seconds() / 3600.0
                flag_hours = round(hours_waiting, 2)
                print(f"    🚩 FLAG: {flag_hours} hrs since msg#{oldest_trailing_msg['index']} left unresponded")

    # ── Compute averages ───────────────────────────────────────────────────────
    def avg_tat(pairs):
        if not pairs:
            return None
        return round(sum(p["tatMinutes"] for p in pairs) / len(pairs), 2)

    return {
        "kamTAT":              avg_tat(kam_pairs),
        "schedulerTAT":        avg_tat(scheduler_pairs),
        "weekdayTAT":          avg_tat(weekday_pairs),
        "flagHours":           flag_hours,          # ← None if no trailing unreplied msgs
        "kamPairsCount":       len(kam_pairs),
        "schedulerPairsCount": len(scheduler_pairs),
        "weekdayPairsCount":   len(weekday_pairs),
        "kamBreakdown":        kam_pairs,
        "schedulerBreakdown":  scheduler_pairs,
        "weekdayBreakdown":    weekday_pairs,
    }


# ==============================
# UPDATE AIRTABLE RECORD
# ==============================

def update_airtable_record(record_id, tat_result, kam_name=None):
    url = f"https://api.airtable.com/v0/{BASE_ID}/{THREAD_TABLE}/{record_id}"

    fields = {
        # KAM TAT
        "KAM TAT":                   tat_result["kamTAT"],
        "KAM TAT Pairs Count":        tat_result["kamPairsCount"],

        # Scheduler TAT
        "Scheduler TAT":              tat_result["schedulerTAT"],
        "Scheduler TAT Pairs Count":  tat_result["schedulerPairsCount"],

        # Weekday TAT
        "Weekday TAT":                tat_result["weekdayTAT"],
        "Weekday TAT Pairs Count":    tat_result["weekdayPairsCount"],

        # Flag → now a number (hours) instead of checkbox
        # Only written if there are unreplied trailing messages; None = clear/skip
        "Flag":                       tat_result["flagHours"],
        # Mark row as processed — Airtable view filter will hide these
    "check":                      True,
    }

    # Add KAM name if resolved (CHANGE 2)
    if kam_name:
        fields["KAM"] = kam_name

    # Remove None values — Airtable doesn't accept None for number/text fields
    fields = {k: v for k, v in fields.items() if v is not None}

    res = requests.patch(url, json={"fields": fields}, headers=AIRTABLE_HEADERS)
    if res.status_code == 200:
        print(
            f"    ✅ Updated {record_id} → "
            f"KAM TAT: {tat_result['kamTAT']} | "
            f"Scheduler TAT: {tat_result['schedulerTAT']} | "
            f"Weekday TAT: {tat_result['weekdayTAT']} | "
            f"Flag (hrs): {tat_result['flagHours']} | "
            f"KAM Name: {kam_name}"
        )
    else:
        print(f"    ❌ Update failed for {record_id}:", res.json())


# ==============================
# SUMMARY PRINTER
# ==============================

def print_summary(all_results):
    print("\n" + "=" * 70)
    print("  FULL SUMMARY — ALL CHANNELS")
    print("=" * 70)

    by_channel = {}
    for r in all_results:
        by_channel.setdefault(r["channelId"], []).append(r)

    grand_kam       = []
    grand_scheduler = []
    grand_weekday   = []
    total_flagged   = 0

    for ch_id, results in sorted(by_channel.items()):
        kam_id = results[0].get("kamSlackId", "Unknown")

        kam_tats  = [r["kamTAT"]       for r in results if r["kamTAT"]       is not None]
        sch_tats  = [r["schedulerTAT"] for r in results if r["schedulerTAT"] is not None]
        wdy_tats  = [r["weekdayTAT"]   for r in results if r["weekdayTAT"]   is not None]
        # Flag is now a float (hours) — count records where flagHours is not None
        flagged   = sum(1 for r in results if r.get("flagHours") is not None)

        grand_kam.extend(kam_tats)
        grand_scheduler.extend(sch_tats)
        grand_weekday.extend(wdy_tats)
        total_flagged += flagged

        def safe_avg(lst):
            return round(sum(lst) / len(lst), 2) if lst else "N/A"

        print(f"\n  Channel  : {ch_id}")
        print(f"  KAM ID   : {kam_id}")
        print(f"  Threads  : {len(results)}  |  Flagged (unreplied): {flagged}")
        print(f"  KAM TAT      : {safe_avg(kam_tats)} mins  ({len(kam_tats)} pairs)")
        print(f"  Scheduler TAT: {safe_avg(sch_tats)} mins  ({len(sch_tats)} pairs)")
        print(f"  Weekday TAT  : {safe_avg(wdy_tats)} mins  ({len(wdy_tats)} pairs)")

    print(f"\n  OVERALL KAM TAT       : {round(sum(grand_kam)/len(grand_kam),2) if grand_kam else 'N/A'} mins")
    print(f"  OVERALL Scheduler TAT : {round(sum(grand_scheduler)/len(grand_scheduler),2) if grand_scheduler else 'N/A'} mins")
    print(f"  OVERALL Weekday TAT   : {round(sum(grand_weekday)/len(grand_weekday),2) if grand_weekday else 'N/A'} mins")
    print(f"  TOTAL Flagged Threads : {total_flagged}")
    print("=" * 70 + "\n")


# ==============================
# MAIN
# ==============================

def run():
    print("=== TAT Calculation — All Channels ===\n")

    # Step 1: Load KAM POC map (channel → KAM slack id)
    kam_map = fetch_kam_poc_map()

    # Step 2: Get all unique channel IDs from thread table
    all_channel_ids = fetch_all_channel_ids()

    all_results   = []
    total_skipped = 0

    # Step 3: Process each channel
    for channel_id in sorted(all_channel_ids):
        kam_info     = kam_map.get(channel_id)
        kam_slack_id = kam_info["slack_id"] if kam_info else None

        print(f"\n{'─'*60}")
        print(f"Channel : {channel_id}")

        # Skip entire channel if no KAM POC mapped
        if not kam_slack_id:
            print(f"⚠️  No KAM POC found for channel {channel_id} — skipping all threads.")
            records = fetch_records_for_channel(channel_id)
            total_skipped += len(records)
            print(f"  Skipped {len(records)} records.")
            continue

        # Scheduler IDs = fixed weekday IDs (excluding KAM POC)
        scheduler_ids = set(FIXED_WEEKDAY_IDS) - {kam_slack_id}

        # All weekday IDs = scheduler + KAM POC
        all_weekday_ids = scheduler_ids | {kam_slack_id}

        print(f"KAM ID       : {kam_slack_id}")
        print(f"Scheduler IDs: {scheduler_ids}")
        print(f"{'─'*60}")

        records = fetch_records_for_channel(channel_id)
        print(f"  Fetched {len(records)} records.")

        channel_skipped = 0

        for record in records:
            record_id   = record["id"]
            fields      = record.get("fields", {})
            thread_id   = fields.get("threadId", record_id)
            day_of_week = fields.get("dayOfWeek", "Unknown")

            print(f"\n  Thread {thread_id} ({day_of_week})...")

            # ── CHANGE 2: Extract KAM name from participants ───────────────────
            kam_name = extract_kam_name_from_participants(fields, kam_slack_id)
            if kam_name:
                print(f"    👤 KAM name found in participants: {kam_name}")
            else:
                print(f"    ⚠️  KAM name not found in participants")

            tat_result = calculate_tat(
                fields,
                kam_slack_id    = kam_slack_id,
                scheduler_ids   = scheduler_ids,
                all_weekday_ids = all_weekday_ids
            )

            if tat_result:
                update_airtable_record(record_id, tat_result, kam_name=kam_name)
                all_results.append({
                    "channelId":    channel_id,
                    "kamSlackId":   kam_slack_id,
                    "dayOfWeek":    day_of_week,
                    "kamTAT":       tat_result["kamTAT"],
                    "schedulerTAT": tat_result["schedulerTAT"],
                    "weekdayTAT":   tat_result["weekdayTAT"],
                    "flagHours":    tat_result["flagHours"],
                    "threadId":     thread_id
                })
            else:
                print("  ⚠️  Skipped — empty thread trail")
                channel_skipped += 1

            time.sleep(0.25)

        total_skipped += channel_skipped
        print(f"\n  Channel done. Processed: {len(records) - channel_skipped}, Skipped: {channel_skipped}")

    print(f"\n\nAll done. Processed {len(all_results)} threads, skipped {total_skipped}.")
    print_summary(all_results)


if __name__ == "__main__":
    run()