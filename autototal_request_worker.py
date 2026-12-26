"""Read-only AutoTotal VIN identification worker."""
import asyncio
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import unicodedata
from urllib.request import urlopen

import websockets
from worker_run_guard import write_worker_result
from robot_cdp_health import ensure_autototal_responsive
from automotive_vocabulary import canonical_terms, expand_technical_request
from oe_english_vocabulary import OE_ENGLISH_PARTS, english_oe_terms

CDP_HTTP = "http://127.0.0.1:9222"
BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("ALBATROS_DATA_DIR", BASE / "data")).resolve()


# The AutoTotal frontend no longer always exposes axios on ``window``.  Keep
# catalogue calls working across frontend releases by falling back to the
# browser's authenticated, same-origin fetch implementation.
AUTOTOTAL_POST_HELPER_JS = r"""async (url, payload, options = {}) => {
  if (globalThis.axios && typeof globalThis.axios.post === 'function') {
    return await globalThis.axios.post(url, payload, options);
  }
  const response = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    ...(options.timeout ? {signal: AbortSignal.timeout(options.timeout)} : {}),
    headers: {
      'Accept': 'application/json, text/plain, */*',
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(payload || {})
  });
  const raw = await response.text();
  let data = {};
  try { data = raw ? JSON.parse(raw) : {}; }
  catch (_) { throw new Error(`AutoTotal a răspuns invalid (${response.status}).`); }
  if (!response.ok) throw new Error(data?.message || `AutoTotal HTTP ${response.status}`);
  return {data};
}"""


def _post_helper_js() -> str:
    return AUTOTOTAL_POST_HELPER_JS


def _load_vehicle_hints(request_id: int, hints_path: Path | None = None) -> dict:
    # AutoTotal is intentionally started before the Inter Cars job is queued.
    # Therefore the DSM snapshot must be passed directly; reading only the
    # later robot job creates a circular dependency and loses the exact engine.
    if hints_path:
        try:
            hints = json.loads(hints_path.read_text(encoding="utf-8"))
            if isinstance(hints, dict) and hints:
                return hints
        except (OSError, ValueError, TypeError):
            pass
    try:
        jobs = json.loads((DATA_DIR / "robot_offer_jobs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for job in jobs if isinstance(jobs, list) else []:
        if int(job.get("request_id") or 0) == int(request_id):
            hints = job.get("vehicle_hints") or {}
            return hints if isinstance(hints, dict) else {}
    return {}


async def _cdp_call(ws, call_id: int, method: str, params: dict | None = None) -> dict:
    await ws.send(json.dumps({"id": call_id, "method": method, "params": params or {}}))
    while True:
        try:
            raw_message = await asyncio.wait_for(ws.recv(), timeout=300 if os.getenv('ALBATROS_QUOTE_TEST_RUN_ID') else 35)
        except asyncio.TimeoutError as exc:
            raise RuntimeError(
                f"AutoTotal nu a răspuns în 35 secunde la {method}; workerul a fost eliberat controlat."
            ) from exc
        message = json.loads(raw_message)
        if message.get("id") == call_id:
            if message.get("error"):
                raise RuntimeError(str(message["error"]))
            return message


def _autototal_target() -> dict:
    targets = json.load(urlopen(f"{CDP_HTTP}/json", timeout=3))
    pages = [item for item in targets if item.get("type") == "page" and "www3.eoriginal.ro" in item.get("url", "")]
    if not pages:
        raise RuntimeError("Fila AutoTotal nu este deschisă în browserul robotului.")
    return pages[0]


async def _evaluate(ws, call_id: int, expression: str, await_promise: bool = False):
    # All cooperating catalogue/technical readers honor the same persisted stop.
    # HTTP pacing for laboratory contexts is enforced at the network boundary.
    from autototal_traffic import Traffic
    Traffic().assert_ready()
    reply = await _cdp_call(ws, call_id, "Runtime.evaluate", {
        "expression": expression, "awaitPromise": await_promise, "returnByValue": True,
    })
    exception = reply.get("result", {}).get("exceptionDetails")
    if exception:
        details = exception.get("exception", {}) if isinstance(exception, dict) else {}
        description = details.get("description") if isinstance(details, dict) else None
        raise RuntimeError(description or exception.get("text") or "Eroare JavaScript AutoTotal")
    result = reply.get("result", {}).get("result", {})
    if result.get("subtype") == "error":
        raise RuntimeError(result.get("description") or "Eroare JavaScript AutoTotal")
    return result.get("value")


async def _wait_value(ws, expression: str, timeout: float = 20):
    deadline = time.monotonic() + timeout
    call_id = 100
    while time.monotonic() < deadline:
        value = await _evaluate(ws, call_id, expression)
        call_id += 1
        if value:
            return value
        await asyncio.sleep(.4)
    raise RuntimeError("AutoTotal nu a încărcat pagina la timp.")


def save(path: Path, payload: dict) -> None:
    write_worker_result(path, payload, os.getenv('ALBATROS_WORKER_RUN_ID'))


def _json_value(value, default):
    """Accept both JSON strings and CDP values already returned by value."""
    if value in (None, ""):
        return default
    if isinstance(value, (dict, list)):
        return value
    return json.loads(value)


def _ambiguous_front_arms(value: str) -> bool:
    text = unicodedata.normalize("NFKD", str(value or "").casefold()).encode("ascii", "ignore").decode("ascii")
    asks_arm = bool(re.search(r"\bbrat(?:e|ele)?\b|\bbascul", text))
    explicit = any(term in text for term in (
        "superior", "inferior", "transversal", "longitudinal", "stanga", "dreapta",
        "bucsa brat", "bucsa bascula", "bascula stanga", "bascula dreapta",
    ))
    return asks_arm and not explicit and bool(re.search(r"\b(?:brate|bratele|toate)\b", text))


def _load_intercars_candidates(output: Path, query: str) -> list[dict]:
    path = output.with_name(output.name.replace("_autototal.json", "_products.json"))
    if not path.exists():
        return []


FILTER_BRANDS = ("MANN-FILTER", "BOSCH", "MAHLE", "HENGST", "PURFLUX")
MECHANICAL_BRANDS = ("TRW", "DELPHI", "LEMFORDER")
BELT_BRANDS = ("CONTITECH", "DAYCO")
ENGINE_OIL_BRANDS = ("CASTROL", "MOTUL", "TEXACO", "HAVOLINE")
# Prefer the established belt/bearing manufacturers.  The remaining names are
# used only for rollers/tensioners when the preferred set has no application
# for the VIN; the belt itself stays restricted to ContiTech and Dayco.
ACCESSORY_KIT_BRANDS = (
    "INA", "SKF", "GATES", "CONTITECH", "DAYCO",
    "SNR", "FEBI", "SWAG", "BTA", "OPTIMAL",
)
BRAND_PREFIXES = {
    "MANN-FILTER": ("MANN-FILTER",),
    "BOSCH": ("BOSCH",),
    "MAHLE": ("MAHLE ORIGINAL", "MAHLE"),
    "HENGST": ("HENGST FILTER", "HENGST"),
    "PURFLUX": ("PURFLUX",),
    "TRW": ("TRW",),
    "DELPHI": ("DELPHI",),
    "LEMFORDER": ("LEMFÖRDER", "LEMFORDER"),
    "CONTITECH": ("CONTITECH",),
    "DAYCO": ("DAYCO",),
    "GATES": ("GATES",),
    "INA": ("INA",),
    "SKF": ("SKF",),
    "SNR": ("SNR",),
    "FEBI": ("FEBI BILSTEIN", "FEBI"),
    "SWAG": ("SWAG",),
    "BTA": ("BTA",),
    "OPTIMAL": ("OPTIMAL",),
}


def _independent_plan(query: str) -> list[dict]:
    from transmission_service_policy import engine_service_requested
    query = expand_technical_request(query)
    text = unicodedata.normalize("NFKD", query.casefold()).encode("ascii", "ignore").decode("ascii")
    plan = []
    if engine_service_requested(query) and ("revizie" in text or "filtre" in text or "filtru" in text):
        plan.extend([
            {"requested_item": "filtru ulei", "search": "filtru ulei", "kind": r"FILTRU\s+ULEI"},
            {"requested_item": "filtru aer", "search": "filtru aer", "kind": r"FILTRU\s+AER"},
            {"requested_item": "filtru combustibil", "search": "filtru combustibil", "kind": r"FILTRU\s+(?:COMBUSTIBIL|MOTORINA|CARBURANT)"},
            {"requested_item": "filtru habitaclu", "search": "filtru habitaclu", "kind": r"FILTRU\s+(?:HABITACLU|POLEN|CABINA)"},
            {
                "requested_item": "bușon baie ulei",
                "search": "șurub de golire baia de ulei",
                "category_search": "lubrifiere",
                "group_search": "șurub de golire baia de ulei",
                "kind": r"(?:SURUB|BUSON).*?(?:GOLIRE|BAIA?\s+DE\s+ULEI)",
                # The exact OE code is resolved from the VIN first. Once the
                # code is known, any same-part aftermarket equivalent may be
                # offered when OE is not available.
                "allow_any_brand": True,
            },
        ])
    if re.search(r"\bpivo(?:t|ti|ți)\b|rotul[aă]\s+suspensie", text, re.I):
        plan.append({"requested_item": "pivot suspensie", "search": "pivot", "kind": r"(?:PIVOT|ARTICULATIE.*SARCINA|ROTULA.*SUSPENSIE)", "brands": MECHANICAL_BRANDS})
    if re.search(r"cap(?:at|ete)?\s+(?:de\s+)?bar[aă]", text, re.I):
        plan.append({"requested_item": "cap de bară direcție", "search": "cap de bara", "kind": r"CAP(?:AT)?\s+(?:DE\s+)?BARA|ARTICULATIE.*DIRECTIE", "brands": MECHANICAL_BRANDS})
    if re.search(r"bielet[aă]\s+(?:axial[aă]|(?:de\s+)?direcție|(?:de\s+)?directie)|bar[aă]\s+axial[aă]", text, re.I):
        plan.append({"requested_item": "bieletă axială direcție", "search": "bieleta directie", "kind": r"BIELETA.*DIRECTIE|BARA.*AXIALA|ARTICULATIE.*AXIALA", "brands": MECHANICAL_BRANDS})
    if re.search(r"bielet[aă].*(?:stabiliz|antiruliu)|(?:stabiliz|antiruliu).*bielet[aă]", text, re.I):
        plan.append({"requested_item": "bieletă bară stabilizatoare", "search": "bieleta antiruliu", "kind": r"BIELETA.*(?:ANTIRULIU|STABILIZ)|TIJA.*ANTIRULIU|SWING\s+SUPPORT", "brands": MECHANICAL_BRANDS})
    if (re.search(r"\bbascul[aă]\b|bra[țt]\s+(?:de\s+)?suspensie", text, re.I)
            and not _ambiguous_front_arms(query)):
        plan.append({"requested_item": "basculă suspensie", "search": "brat suspensie", "kind": r"(?:BRAT|BASCULA).*SUSPENSIE|BRAT.*TRANSVERSAL", "brands": MECHANICAL_BRANDS})
    if re.search(r"pl[aă]cu[țt].*(?:spate|posterior)|(?:spate|posterior).*pl[aă]cu[țt]", text, re.I):
        plan.append({"requested_item": "plăcuțe frână spate", "search": "placute frana", "kind": r"PLACUTE.*FRANA", "brands": ("TEXTAR", "TRW")})
    if re.search(r"pl[aă]cu[țt].*(?:fa[țt][aă]|anterior)|(?:fa[țt][aă]|anterior).*pl[aă]cu[țt]", text, re.I):
        plan.append({"requested_item": "plăcuțe frână față", "search": "placute frana", "kind": r"PLACUTE.*FRANA", "brands": ("TEXTAR", "TRW")})
    if re.search(r"disc(?:uri)?.*(?:fa[țt][aă]|anterior)|(?:fa[țt][aă]|anterior).*disc", text, re.I):
        plan.append({"requested_item": "discuri frână față", "search": "disc frana", "kind": r"DISC(?:URI)?\s+FRANA", "brands": ("TEXTAR", "TRW")})
    if re.search(r"etrier.*(?:spate|posterior)|(?:spate|posterior).*etrier", text, re.I):
        plan.append({"requested_item": "etrier frână spate", "search": "etrier frana", "kind": r"ETRIER.*FRANA", "brands": ("TEXTAR", "TRW")})
    accessory_belt_requested = (
        "curea" in text
        and any(word in text for word in ("accesor", "acessor", "agregat", "auxiliar"))
    )
    accessory_kit_requested = accessory_belt_requested and "kit" in text
    if accessory_belt_requested:
        plan.append({
            "requested_item": "curea accesorii",
            "search": "curea transmisie cu caneluri",
            "kind": r"CUREA\s+TRANSMISIE\s+CU\s+CANELURI",
            "brands": BELT_BRANDS,
        })
    if accessory_kit_requested:
        # AutoTotal exposes every component in a distinct standard-catalogue
        # group.  A search for the belt alone therefore cannot complete a kit.
        plan.extend([
            {
                "requested_item": "kit curea accesorii complet",
                "search": "set curea transmisie cu caneluri",
                "category_search": "curea transmisie cu caneluri",
                "group_search": "set curea transmisie cu caneluri",
                "kind": r"SET\s+CUREA\s+TRANSMISIE\s+CU\s+CANELURI|KIT.*CUREA",
                "brands": ACCESSORY_KIT_BRANDS,
            },
            {
                "requested_item": "rolă ghidare curea accesorii",
                "search": "rola ghidare conducatoare",
                "category_search": "curea transmisie cu caneluri",
                "group_search": "rola ghidare conducatoare",
                "kind": r"ROLA\s+(?:GHIDARE|CONDUCATOARE|CONDUCERE)|ROLA.*CUREA",
                "brands": ACCESSORY_KIT_BRANDS,
            },
            {
                "requested_item": "întinzător curea accesorii",
                "search": "rola intinzatoare",
                "category_search": "curea transmisie cu caneluri",
                "group_search": "rola intinzatoare",
                "kind": r"(?:ROLA\s+INTINZATOARE|INTINZATOR|DISPOZITIV.*INTINDERE)",
                "brands": ACCESSORY_KIT_BRANDS,
            },
            {
                "requested_item": "pompă de apă",
                "search": "pompa apa",
                "category_search": "pompa apa garnitura",
                "group_search": "pompa apa",
                "kind": r"POMPA\s+APA",
                "brands": ACCESSORY_KIT_BRANDS,
            },
        ])
    return plan


async def _discover_candidate(ws, item: dict, call_id: int) -> dict | None:
    raise RuntimeError("_discover_candidate necesită catalogul standard AutoTotal")


def _type_detail(type_row: dict, key_id: int) -> list[str]:
    return [str(x.get("addInfoKeyValueField") or "") for x in type_row.get("typeDetailsField") or []
            if x.get("addInfoKeyIdField") == key_id]


def _select_vehicle_type(types: list[dict], lx_name: str, engine: str, drivetrain: str,
                         year: int | None, power_kw: int | None = None, *,
                         displacement_cc=None,gearbox='',fuel='',engine_candidates=None) -> dict | None:
    """Select the TecDoc type using only VIN data returned independently by AutoTotal."""
    original_count=len(types or [])
    # A VIN response with a single TecDoc type is already unambiguous even if
    # the visible page omits engine/year fields (common on PSA/Stellantis).
    compact=lambda s:re.sub('[^A-Z0-9]','',str(s or '').upper())
    primary=compact(engine)
    pool={compact(x) for x in re.split(r'[,/;|]+',str(engine_candidates or '')) if compact(x)}
    # A DSM list is a set of admissible engine codes, never one exact VIN code.
    exact_primary=bool(primary and any(primary==compact(e) for r in types or [] for e in _type_detail(r,-4)))
    primary_family_known=bool(primary and any(primary[:3]==compact(e)[:3] for r in types or [] for e in _type_detail(r,-4)))
    compatible=[];evidence={}
    for row in types or []:
        engines={compact(x) for x in _type_detail(row,-4)}
        exact=primary in engines if primary else False
        # A decoder's proprietary aggregate ID is not necessarily a TecDoc
        # engine code (BMW, for example, exposes separate internal identifiers).
        # Only a code recognized in the candidate engine domain can exclude a
        # different code. Year, power, capacity and gearbox remain hard guards.
        secondary=bool(pool&engines) and (not primary or not primary_family_known or any(x[:3]==primary[:3] for x in pool&engines))
        if exact_primary and engines and not exact:continue
        if not exact_primary and pool and any(pool&{compact(e) for e in _type_detail(r,-4)} for r in types or []) and engines and not secondary:continue
        powers=[float(x.replace(',','.')) for x in _type_detail(row,5) if re.fullmatch(r'\d+(?:[.,]\d+)?',x)]
        if power_kw is not None and powers and min(abs(float(power_kw)-x) for x in powers)>(1 if exact or secondary else 0):continue
        cc=[int(x) for x in _type_detail(row,6) if x.isdigit()]
        if displacement_cc and cc:
            tolerance=50 if int(displacement_cc)%100==0 else 0
            if min(abs(int(displacement_cc)-x) for x in cc)>tolerance:continue
        starts=[int(x[:4]) for x in _type_detail(row,3) if re.fullmatch(r'\d{6}',x)]
        ends=[int(x[:4]) for x in _type_detail(row,4) if re.fullmatch(r'\d{6}',x)]
        if year and ((starts and year<min(starts)) or (ends and year>max(ends))):continue
        name=str(row.get('typeNameField') or '')
        awd=bool(re.search(r'4x4|4wd|awd|4matic|4motion|xdrive',name,re.I))
        if drivetrain=='4x2' and awd:continue
        # An absent AWD word is not proof of FWD; retain otherwise compatible rows.
        boxes=_type_detail(row,-5)
        known_box=[x for x in boxes if compact(x) and re.search(r'(?<![A-Z0-9])'+re.escape(compact(x))+r'(?![A-Z0-9])',re.sub(r'[^A-Z0-9]+',' ',str(gearbox).upper()))]
        if boxes and gearbox and not known_box and any(re.search(r'(?<![A-Z0-9])'+re.escape(compact(x))+r'(?![A-Z0-9])',re.sub(r'[^A-Z0-9]+',' ',str(gearbox).upper())) for r in types or [] for x in _type_detail(r,-5)):continue
        fuels=_type_detail(row,10)
        if fuel and fuels and _plain(fuel) not in {_plain(x) for x in fuels}:continue
        compatible.append(row);evidence[id(row)]=dict(exact=exact,secondary=secondary,box=bool(known_box),power=power_kw is not None and bool(powers),cc=bool(displacement_cc and cc))
    types=compatible
    if len(types)==1:
        e=evidence[id(types[0])]
        if original_count==1:return types[0]
        if len(compatible)==1 and (exact_primary or e['secondary'] or e['box'] or (e['power'] and e['cc'])):return types[0]
        # The provider itself returned one VIN type, without contradicting facts.
        if not any((primary,pool,power_kw,displacement_cc,gearbox,fuel)):return types[0]
    model_number = (re.search(r"\b(\d{3})\s*(?:KB|CDI)?\b", lx_name or "", re.I) or [None, ""])[1]
    normalized_engine = re.sub(r"[^A-Z0-9]", "", (engine or "").upper())
    ranked = []
    for row in types or []:
        name = str(row.get("typeNameField") or "")
        score = 0
        if model_number and re.search(rf"^\s*{re.escape(model_number)}\b", name):
            score += 100
        engines = _type_detail(row, -4)
        exact_engine = bool(normalized_engine) and any(
            normalized_engine == re.sub(r"[^A-Z0-9]", "", x.upper())
            or normalized_engine.endswith(re.sub(r"[^A-Z0-9]", "", x.upper()))
            or re.sub(r"[^A-Z0-9]", "", x.upper()).endswith(normalized_engine)
            for x in engines
        )
        if exact_engine:
            score += 80
        elif normalized_engine and any(
            normalized_engine[:3] == re.sub(r"[^A-Z0-9]", "", x.upper())[:3]
            for x in engines
            if len(re.sub(r"[^A-Z0-9]", "", x.upper())) >= 3
        ):
            # VIN decoders and TecDoc may use different suffixes for the same
            # engine family (for example BMW N57Z vs N57 D30 B).
            score += 40
        candidate_powers = [int(x) for x in _type_detail(row, 5) if str(x).isdigit()]
        if power_kw is not None and candidate_powers:
            power_delta = min(abs(power_kw - value) for value in candidate_powers)
            # DSM and TecDoc sometimes differ by 1 kW through conversion or
            # rounding. Accept that only when the engine code is an exact VIN match.
            score += 100 if power_delta == 0 or (power_delta == 1 and exact_engine) else -250
        is_van = bool(re.search(r"\bVAN\b", name, re.I))
        vin_says_van = bool(re.search(r"\bVAN\b", lx_name or "", re.I))
        if is_van != vin_says_van:
            score -= 200
        is_4x4 = bool(re.search(r"(?:\b(?:4X4|4WD|AWD|4MATIC|4MOTION)\b|XDRIVE)", name, re.I))
        if drivetrain == "4x2":
            score += 40 if not is_4x4 else -200
        elif drivetrain == "4x4":
            score += 40 if is_4x4 else -100
        starts = [int(x[:4]) for x in _type_detail(row, 3) if re.fullmatch(r"\d{6}", x)]
        ends = [int(x[:4]) for x in _type_detail(row, 4) if re.fullmatch(r"\d{6}", x)]
        if year:
            if starts and year < min(starts):
                score -= 50
            elif ends and year > max(ends):
                score -= 50
            else:
                score += 10
        ranked.append((score, row))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    if not ranked:return None
    best_engine=any(normalized_engine==re.sub(r'[^A-Z0-9]','',x.upper()) for x in _type_detail(ranked[0][1],-4)) if normalized_engine else False
    if ranked[0][0]<100 and not (best_engine and ranked[0][0]>=80):return None
    top=[r for score,r in ranked if score==ranked[0][0]]
    # Equal evidence for distinct source identities is ambiguity, not a rank.
    identities={str(r.get('typeIdField') or r.get('typeID') or r.get('typeId') or repr(r)) for r in top}
    return top[0] if len(identities)==1 else None


def _decoded_drivetrain(native_drive):
    value=_plain(str(native_drive or '')).strip()
    value=re.sub(r'^(?:lhd|rhd)\s+','',value)
    if re.fullmatch(r'2wd|4x2|fwd|rwd|front wheel drive|rear wheel drive|tractiune fata|tractiune spate',value):return '4x2'
    if re.fullmatch(r'4wd|awd|4x4|e4x4|4motion|4matic|all wheel drive',value):return '4x4'
    return None


def _resolve_unique_power_from_types(types: list[dict], engine: str,
                                     year: int | None = None) -> dict:
    """Resolve kW only when every exact-engine, date-compatible type agrees."""
    normalized_engine = re.sub(r"[^A-Z0-9]", "", str(engine or "").upper())
    if not normalized_engine:
        return {"status": "insufficient_vehicle_data", "power_candidates_kw": []}
    powers: set[int] = set()
    matching_type_ids: list[str] = []
    for row in types or []:
        engines = {
            re.sub(r"[^A-Z0-9]", "", value.upper())
            for value in _type_detail(row, -4) if str(value).strip()
        }
        if normalized_engine not in engines:
            continue
        starts = [int(x[:4]) for x in _type_detail(row, 3) if re.fullmatch(r"\d{6}", x)]
        ends = [int(x[:4]) for x in _type_detail(row, 4) if re.fullmatch(r"\d{6}", x)]
        if year and ((starts and year < min(starts)) or (ends and year > max(ends))):
            continue
        row_powers = {int(x) for x in _type_detail(row, 5) if str(x).isdigit()}
        if not row_powers:
            continue
        powers.update(row_powers)
        matching_type_ids.append(str(row.get("typeIdField") or ""))
    if len(powers) == 1:
        return {
            "status": "resolved",
            "power_kw": next(iter(powers)),
            "engine_code": str(engine or "").upper(),
            "matching_type_ids": matching_type_ids,
            "source": "AutoTotal TecDoc — cod motor exact și putere unică",
        }
    return {
        "status": "ambiguous" if powers else "not_found",
        "engine_code": str(engine or "").upper(),
        "power_candidates_kw": sorted(powers),
        "matching_type_ids": matching_type_ids,
    }


def _oe_vin_targets(query: str) -> list[dict]:
    """Map workshop wording to stable AutoTotal/Laximo VIN catalogue groups."""
    requested_canonicals = canonical_terms(query)
    query = expand_technical_request(query)
    text = unicodedata.normalize("NFKD", query.casefold()).encode("ascii", "ignore").decode("ascii")
    targets = []

    def local_position(part_pattern: str) -> str | None:
        """Read axle only from the words next to this part in a multi-part request."""
        match = re.search(part_pattern, text)
        if not match:
            return None
        start, end = max(0, match.start() - 24), min(len(text), match.end() + 36)
        nearby = text[start:end]
        positions = []
        for position_match in re.finditer(r"\b(fata|anterior|spate|posterior)\b", nearby):
            absolute_start = start + position_match.start()
            absolute_end = start + position_match.end()
            distance = (match.start() - absolute_end if absolute_end <= match.start()
                        else absolute_start - match.end() if absolute_start >= match.end()
                        else 0)
            axle = "front" if position_match.group(1) in {"fata", "anterior"} else "rear"
            positions.append((max(0, distance), absolute_start, axle))
        return min(positions)[2] if positions else None

    accessory_kit_requested = (
        "kit" in text and "curea" in text
        and any(word in text for word in ("accesor", "acessor", "agregat", "auxiliar"))
    )
    if accessory_kit_requested:
        # A kit alias is one customer phrase, but the OE catalogue contains
        # separate VIN rows. Expand it before any aftermarket search so OE
        # codes remain the primary identifiers.
        targets.extend([
            {
                "requested_item": "curea accesorii",
                "group_id": 10531,
                "terms": ("ribbed v-belt", "serpentine belt", "drive belt"),
                "exclude": ("timing",),
                "allowed_brands": ("CONTITECH", "DAYCO", "OE"),
            },
            {
                "requested_item": "întinzător curea accesorii",
                "group_id": 10534,
                "terms": ("belt tensioner", "tensioner pulley", "tensioning device"),
                "exclude": ("timing",),
                "allowed_brands": ACCESSORY_KIT_BRANDS + ("OE",),
            },
            {
                "requested_item": "rolă ghidare curea accesorii",
                # Mercedes places the guide/idler and tensioner in the same
                # auxiliary-drive diagram returned by this VIN group.
                "group_id": 10534,
                "terms": ("idler pulley", "guide pulley", "deflection pulley"),
                "exclude": ("timing",),
                "allowed_brands": ACCESSORY_KIT_BRANDS + ("OE",),
            },
        ])

    if "amortiz" in text:
        shock_position = local_position(r"amortiz\w*")
        rear_only = shock_position == "rear"
        targets.append({"requested_item": "amortizor spate" if rear_only else "amortizor față",
                        "group_id": 10221,
                        "terms": english_oe_terms("amortizor") + ("amortizor",),
                        "exclude": ("tampon", "bucsa", "mount", "bearing", "auxiliary"),
                        "allowed_brands": ("SACHS", "BILSTEIN", "KYB", "OE"),
                        "front": not rear_only, "rear": rear_only})
    if any(term in text for term in ("protectie praf", "burduf", "kit protectie")):
        targets.append({"requested_item": "kit protecție praf amortizor față", "group_id": 10221,
                        "terms": ("burduf", "tub protectie", "tampon limitator"), "front": "fata" in text})
    if "rulment sarcina" in text or "flansa amortiz" in text:
        targets.append({"requested_item": "rulment sarcină față", "group_id": 10471,
                        "terms": ("rulment", "suportul piciorului suspensiei"), "front": "fata" in text})
    if re.search(r"\bpivo(?:t|ti)\b|rotula", text):
        targets.append({"requested_item": "pivot suspensie", "group_id": 10681,
                        "terms": english_oe_terms("pivot suspensie") + ("pivot", "rotula", "articulatie"), "front": True})
    if "bielet" in text and any(term in text for term in ("stabiliz", "antiruliu")):
        link_position = local_position(r"bielet\w*.{0,30}(?:stabiliz|antiruliu)|(?:stabiliz|antiruliu).{0,30}bielet\w*")
        targets.append({"requested_item": "bieletă bară stabilizatoare", "group_id": 10690,
                        # BMW/Laximo calls these parts "Swing support".  Keep
                        # the workshop terms too for other manufacturers.
                        "terms": english_oe_terms("bieletă bară stabilizatoare") + ("bieleta", "tija"),
                        "exclude": ("stabilizer support", "repair kit"),
                        "category_aliases": ("brat/bieleta suspensie, stabilizator", "bieleta antiruliu"),
                        "front": link_position != "rear",
                        "rear": link_position == "rear",
                        "allowed_brands": MECHANICAL_BRANDS + ("OE",)})
    if (re.search(r"\bbascul|\bbrat(?:ele)?(?:\s+(?:de\s+)?suspensie|\s+(?:pe\s+)?fata)?\b", text)
            and "bucsa" not in text and "bara stabiliz" not in text
            and not _ambiguous_front_arms(query)):
        targets.append({"requested_item": "basculă suspensie", "group_id": 10681,
                        "terms": english_oe_terms("braț suspensie") + ("brat transversal", "brat suspensie"),
                        "exclude": ("lager", "bucsa", "suport"),
                        "allowed_brands": MECHANICAL_BRANDS,
                        "front": "spate" not in text,
                        "left": bool(re.search(r"\bstg\b|stanga", text)),
                        "right": bool(re.search(r"\bdr\b|dreapta", text))})
    if re.search(r"cap(?:at)?\s+(?:de\s+)?bara", text):
        targets.append({"requested_item": "cap de bară direcție", "group_id": 10298,
                        "terms": english_oe_terms("capăt de bară direcție") + ("cap bara de directie",),
                        "allowed_brands": MECHANICAL_BRANDS,
                        "left": bool(re.search(r"\bstg\b|stanga", text)),
                        "right": bool(re.search(r"\bdr\b|dreapta", text))})
    # A common workshop formulation is "discuri placute fata spate".  It asks
    # for both axles; choosing only the closest axle silently dropped the rear
    # set from the offer.
    both_brake_axles = bool(re.search(
        r"disc\w*[^,;.]{0,25}placut\w*[^,;.]{0,20}\bfata\b[^,;.]{0,12}\bspate\b",
        text,
    ))
    pad_position = local_position(r"placut\w*") if "placut" in text else None
    if pad_position == "rear" or both_brake_axles:
        targets.append({"requested_item": "plăcuțe frână spate", "group_id": 10130,
                        "terms": ("repair kit, brake pads asbestos-free",), "rear": True,
                        "require_position_context": True,
                        "allowed_brands": ("TEXTAR", "TRW", "OE")})
        targets.append({"requested_item": "senzor uzură plăcuțe spate", "group_id": 10130,
                        "terms": ("brake pad wear sensor", "sensor, brake pad wear"), "rear": True,
                        "require_position_context": True,
                        "allowed_brands": ("TEXTAR", "TRW", "OE")})
    if pad_position == "front" or both_brake_axles:
        targets.append({"requested_item": "plăcuțe frână față", "group_id": 10130,
                        # The BMW "Value Line" unit also exposes a rear set in
                        # the front diagram.  The repair-kit row is axle exact.
                        "terms": ("repair kit, brake pads asbestos-free",),
                        "front": True, "require_position_context": True,
                        "allowed_brands": ("TEXTAR", "TRW", "OE")})
        targets.append({"requested_item": "senzor uzură plăcuțe față", "group_id": 10130,
                        "terms": ("brake pad wear sensor, front",), "front": True,
                        "require_position_context": True,
                        "allowed_brands": ("TEXTAR", "TRW", "OE")})
    disc_position = local_position(r"disc(?:uri)?") if "disc" in text else None
    if disc_position == "front" or both_brake_axles:
        targets.append({"requested_item": "discuri frână față", "group_id": 10130,
                        "terms": ("brake disc",), "front": True,
                        "require_position_context": True,
                        "allowed_brands": ("TEXTAR", "TRW", "OE"),
                        "forced_quantity": 2})
    if disc_position == "rear" or both_brake_axles:
        targets.append({"requested_item": "discuri frână spate", "group_id": 10132,
                        "terms": ("brake disc",), "rear": True,
                        "require_position_context": True,
                        "allowed_brands": ("TEXTAR", "TRW", "OE"),
                        "forced_quantity": 2})
    if re.search(r"etrier.*(?:spate|posterior)|(?:spate|posterior).*etrier", text):
        targets.append({"requested_item": "etrier frână spate", "group_id": 10130,
                        "terms": ("carcasa etrier frana",), "rear": True,
                        "allowed_brands": ("TEXTAR", "TRW", "OE"),
                        "left": bool(re.search(r"\bstg\b|stanga", text)),
                        "right": bool(re.search(r"\bdr\b|dreapta", text))})

    # The remaining workshop vocabulary uses the same conservative OE path.
    # These specs cover every currently supported Romanian canonical term, so
    # adding a client/mechanic alias does not require another browser rule.
    hard_coded = {
        "amortizor", "flanșă amortizor", "rulment sarcină amortizor",
        "pivot suspensie", "bieletă bară stabilizatoare", "braț suspensie",
        "capăt de bară direcție", "set plăcuțe frână spate",
        "set plăcuțe frână față", "etrier frână spate",
    }
    for canonical in requested_canonicals:
        if canonical in hard_coded:
            continue
        spec = OE_ENGLISH_PARTS.get(canonical) or {}
        if not spec.get("group_id") or not spec.get("terms"):
            continue
        front = "față" in canonical or "punte față" in canonical
        rear = "spate" in canonical or "punte spate" in canonical
        targets.append({
            "requested_item": canonical,
            "group_id": int(spec["group_id"]),
            "terms": tuple(spec["terms"]),
            "front": front,
            "rear": rear,
            "require_position_context": bool(front or rear),
        })

    # The standard-search plan is also the complete list of concrete parts
    # understood from this request.  Give every one an OE attempt when the
    # vocabulary has a VIN-catalogue mapping; this prevents a new alias from
    # silently bypassing OE and going straight to TecDoc.
    plan_to_canonical = {
        "filtru ulei": "filtru ulei",
        "filtru aer": "filtru aer",
        "filtru combustibil": "filtru combustibil",
        "filtru habitaclu": "filtru habitaclu",
        "bușon baie ulei": "bușon golire baie ulei",
        "curea accesorii": "curea accesorii",
        "rolă ghidare curea accesorii": "rolă ghidare curea accesorii",
        "întinzător curea accesorii": "rolă întinzătoare",
        "pompă de apă": "pompă de apă",
        "pivot suspensie": "pivot suspensie",
        "cap de bară direcție": "capăt de bară direcție",
        "bieletă axială direcție": "bieletă axială direcție",
        "bieletă bară stabilizatoare": "bieletă bară stabilizatoare",
        "basculă suspensie": "braț suspensie",
    }
    existing = {(_plain(row.get("requested_item")), int(row.get("group_id") or 0)) for row in targets}
    for item in _independent_plan(query):
        requested_item = str(item.get("requested_item") or "")
        canonical = plan_to_canonical.get(requested_item)
        spec = OE_ENGLISH_PARTS.get(canonical or "") or {}
        group_id = int(spec.get("group_id") or 0)
        if not group_id or (_plain(requested_item), group_id) in existing:
            continue
        targets.append({
            "requested_item": requested_item,
            "group_id": group_id,
            "terms": tuple(spec.get("terms") or ()),
            "allowed_brands": (() if item.get("allow_any_brand") else
                               tuple(item.get("brands") or ()) + ("OE",)),
        })
        existing.add((_plain(requested_item), group_id))
    # Localized VAG diagrams use Romanian names. Explicit dual-axle requests
    # must retain both axles for each component.
    for pattern, requested, terms, quantity in (
            (r'discur\w*\s+(?:de\s+)?frana\s+fata\s+si\s+spate', 'discuri frână', ('brake disc','disc de frana','disc frana'), 2),
            (r'placut\w*\s+(?:de\s+)?frana\s+fata\s+si\s+spate', 'plăcuțe frână', ('repair kit, brake pads','set of brake pads','placute de frana','placute frana'), 1)):
        if re.search(pattern, text):
            family = 'disc' if requested.startswith('discuri') else 'placut'
            targets = [row for row in targets if family not in _plain(row['requested_item']) or 'senzor' in _plain(row['requested_item'])]
            for axle, label in (('front','față'),('rear','spate')):
                targets.append({'requested_item':requested+' '+label,'group_id':10130,'terms':terms,
                                axle:True,'require_position_context':True,'forced_quantity':quantity,
                                'allowed_brands':('TEXTAR','TRW','OE')})
    for target in targets:
        wanted = _plain(target['requested_item'])
        aliases = ()
        if 'disc' in wanted and 'fran' in wanted:
            aliases = ('disc de frana', 'disc frana')
        elif 'placut' in wanted and 'senzor' not in wanted:
            aliases = ('placute de frana', 'placute frana', 'set garnituri pt.frana cu disc', 'set garnituri pt. frana cu disc', 'set garnituri de frana', 'set garnituri frane')
        elif 'senzor' in wanted and 'uzur' in wanted:
            aliases = ('senzor uzura', 'indicator uzura')
        target['terms'] = tuple(dict.fromkeys(tuple(target['terms']) + aliases))
    return targets


async def _discover_oe_vin_candidates(ws, identification: dict, vin: str,
                                      query: str, call_id: int = 700, *, targets=None,
                                      on_candidates=None, read_diagnostics=None,reference_only=False) -> list[dict]:
    """Read exact OE codes from the VIN graphical catalogue, without TecDoc."""
    lx_rows = list((identification.get("lx_catalog") or {}).values())
    if not lx_rows:
        return []
    lx = lx_rows[0]
    catalog = str(lx.get("catalog") or "")
    ssd = str(lx.get("ssd") or "")
    if not catalog or not ssd:
        return []
    if reference_only:
        from quote_test_oe_evidence import reference_evidence
        from quote_test_oe_names import contextual_match
    found, seen = [], set()
    # Several requested parts often share one graphical catalogue group. Read
    # that group once and apply every axle-specific target to the same snapshot;
    # repeated calls were occasionally throttled and produced a partial offer.
    group_cache: dict[tuple, dict] = {}
    for index, target in enumerate(_oe_vin_targets(query) if targets is None else targets):
        group_id = int(target["group_id"])
        if target.get('full_category_id'):
            from quote_test_oe_catalogue import unit_scope_key
            cache_key=('full',group_id,unit_scope_key(target))
        else:cache_key=('quick',group_id)
        if cache_key not in group_cache:
            payload = {"t_id": "0", "c_id": catalog, "s_id": ssd,
                       "g_id": group_id, "vin": vin}
            expression = "(async()=>{const post=%s;return JSON.stringify((await post('/car/get-lcar-categ',%s)).data?.result||{});})()" % (_post_helper_js(), json.dumps(payload))
            try:
                if target.get('full_category_id'):
                    from quote_test_oe_catalogue import full_group
                    import sys
                    group_cache[cache_key]=await full_group(sys.modules[__name__],ws,payload,target,call_id+index*10)
                else:
                    raw = await _evaluate(ws, call_id + index, expression, True)
                    group_cache[cache_key] = _json_value(raw, {})
            except Exception as exc:
                # One inaccessible OE diagram must not discard other results
                # or prevent the independent TecDoc/oil search.
                group_cache[cache_key] = {}
                category=None
                if reference_only:
                    from quote_test_worker import failure_category
                    category=failure_category(str(exc))
                if read_diagnostics is not None:
                    read_diagnostics.append(dict(group_id=group_id,kind=cache_key[0],status='read_failed',exception=type(exc).__name__,category=category))
                if category in {'authentication_required','read_forbidden_or_throttled','read_throttled','provider_access_blocked','provider_unavailable'}:break
        result = group_cache[cache_key]
        if read_diagnostics is not None:
            native_details=[d for g in result.get('groups') or [] for u in g.get('units') or [] for d in u.get('details') or []]
            positives=[d for d in native_details if d.get('match')==1]
            read_diagnostics.append(dict(group_id=group_id,kind=cache_key[0],status='read' if result else 'empty',
                requested_item=target['requested_item'],category_scan=target.get('category_scan'),unit_scan=result.get('read_diagnostics'),
                native_detail_count=len(native_details),native_positive_detail_count=len(positives),
                native_positive_name_samples=list(dict.fromkeys(str(d.get('name') or '') for d in positives))[:24]))
        for group in result.get("groups") or []:
            for unit in group.get("units") or []:
                unit_note = " ".join(str(x.get("value") or "") for x in unit.get("attributes") or [])
                position_context = " ".join((str(group.get("name") or ""), str(unit.get("name") or ""), unit_note))
                unit_norm = unicodedata.normalize("NFKD", position_context.casefold()).encode("ascii", "ignore").decode("ascii")
                position_tokens = {token.strip() for token in unit_norm.split(";")}
                has_front = bool(re.search(r"\b(?:front|fata|anterior)\b", unit_norm))
                has_rear = bool(re.search(r"\b(?:rear|spate|posterior)\b", unit_norm))
                if target.get("front") and has_rear and not has_front:
                    continue
                if target.get("rear") and has_front and not has_rear:
                    continue
                if target.get("require_position_context") and target.get("front") and not has_front:
                    continue
                if target.get("require_position_context") and target.get("rear") and not has_rear:
                    continue
                for detail in unit.get("details") or []:
                    code = re.sub(r"\s+", "", str(detail.get("oem") or "").upper())
                    name = str(detail.get("name") or "").strip()
                    name_norm = unicodedata.normalize("NFKD", name.casefold()).encode("ascii", "ignore").decode("ascii")
                    detail_values = " ".join(str(x.get("value") or "") for x in detail.get("attributes") or [])
                    detail_norm = unicodedata.normalize("NFKD", detail_values.casefold()).encode("ascii", "ignore").decode("ascii")
                    # The native OE catalogues vary punctuation (EGR-valve,
                    # oil-filter, profile-gasket). Match component words rather
                    # than treating a hyphen as a different physical part.
                    def component_words(value):
                        value=unicodedata.normalize('NFKD',str(value).casefold()).encode('ascii','ignore').decode('ascii')
                        return ' '.join(re.sub(r'[^a-z0-9]+',' ',value).split())
                    name_words=component_words(name_norm)
                    name_matches = any(component_words(term) in name_words for term in target['terms'] if component_words(term))
                    if reference_only and not name_matches:
                        name_matches=contextual_match(target,name,position_context,detail)
                    if (_revision_product_kind(target['requested_item']) == 'oil_drain_plug'
                            and re.match(r'^screw plug(?:\b|,)', name_norm)
                            and re.search(r'\boil (?:pan|sump)\b', unit_norm)):
                        name_matches = True
                    # A housing/cover may include a sensor or gasket. Those
                    # words describe supplied accessories after "contains /
                    # with", not the identity of the main OE component.
                    main_description=re.split(r'\b(?:with|incl(?:uding|udes|uded)?|contain(?:s|ing)?|contine|inclusiv|include|cu)\b',name_norm,maxsplit=1)[0]
                    if (not code or not name_matches
                            or any(component_words(term) in component_words(main_description) for term in target.get("exclude", ()) if component_words(term))):
                        continue
                    if "nu pentru acest model" in (name_norm + " " + detail_norm):
                        continue
                    if any(x.get("key") == "archiveStatus" for x in detail.get("attributes") or []):
                        continue
                    wanted = _plain(target['requested_item'])
                    if ('fran' in wanted or 'placut' in wanted) and not _oe_option_allowed(target, name, 'OE'):
                        continue
                    if target.get("left") and "dreapta" in detail_norm and "stanga" not in detail_norm:
                        continue
                    if target.get("right") and "stanga" in detail_norm and "dreapta" not in detail_norm:
                        continue
                    combined_norm = name_norm + " " + detail_norm
                    inferred_left = bool(target.get("left") or re.search(r"\b(?:left|stanga)\b", combined_norm))
                    inferred_right = bool(target.get("right") or re.search(r"\b(?:right|dreapta)\b", combined_norm))
                    key = (target["requested_item"], code)
                    if key in seen:
                        continue
                    seen.add(key)
                    attributes = detail.get("attributes") or []
                    amount = next((x.get("value") for x in attributes
                                   if x.get("key") == "amount"), None)
                    quantity_match = re.search(r"\d+", str(target.get("forced_quantity") or amount or ""))
                    quantity = int(quantity_match.group()) if quantity_match else 1
                    catalog_notes = [str(x.get("value") or "").strip() for x in attributes
                                     if x.get("key") not in {"amount", "archiveStatus"} and str(x.get("value") or "").strip()]
                    found.append({
                        "requested_item": target["requested_item"],
                        "manufacturer_ref": code,
                        "oe_code": code,
                        "brand": "OE",
                        "description": name,
                        "quantity": quantity,
                        "source_quantity_raw": amount,
                        "quantity_source": "VIN/OE diagram amount" if amount is not None and not target.get('forced_quantity') else "unconfirmed_axle_assumption" if target.get('forced_quantity') else "unconfirmed_default",
                        "quantity_confirmed": False,
                        "unit_confirmed": False,
                        "position": "SPATE" if target.get("rear") else ("FATA" if target.get("front") else None),
                        "side": "STANGA" if inferred_left else ("DREAPTA" if inferred_right else None),
                        "allowed_brands": list(target.get("allowed_brands") or ()),
                        "catalog_group_id": target["group_id"],
                        "catalog_unit": unit.get("name"),
                        "component_only": target.get("component_only",False),
                        **({'source_component_demand':target['source_component_demand']} if target.get('source_component_demand') else {}),
                        "vin_exact": True,
                        "identification_confidence": "VIN_EXACT_OE",
                        "requires_human_review": bool(catalog_notes),
                        "catalog_notes": catalog_notes,
                        "match": int(detail.get("match") or 0),
                        "source": "AutoTotal catalog OE după VIN",
                        **(reference_evidence(detail,unit,context_bound=len(lx_rows)==1)
                           if reference_only else {}),
                    })
        if on_candidates is not None:
            # A later slow diagram must not erase already parsed native codes.
            await on_candidates(found)
        if any(f.get('category') in {'authentication_required','read_forbidden_or_throttled','read_throttled',
                'provider_access_blocked','provider_unavailable'} for f in (result.get('read_diagnostics') or {}).get('failed_units') or []):
            break
    return sorted(found, key=lambda row: (-int(row.get("match") or 0), row["requested_item"], row["manufacturer_ref"]))


async def _standard_categories(ws, type_id: str, call_id: int) -> dict:
    script = """(async()=>{
      const post=%s;
      const r=await post('/car/getCategs',%s);
      return JSON.stringify(r?.data?.result||{});
    })()""" % (_post_helper_js(), json.dumps(dict(typeID=str(type_id))))
    return _json_value(await _evaluate(ws, call_id, script, True), {})


def _rank_standard_models(models: list[dict], wanted_model: str) -> list[dict]:
    """Prefer the decoded chassis/body code over a longer family label."""
    wanted_tokens = set(re.findall(r'[a-z0-9]+', str(wanted_model or '').casefold()))
    chassis = {token for token in wanted_tokens if re.search(r'[a-z]', token) and re.search(r'\d', token)}
    def rank(row):
        tokens = set(re.findall(r'[a-z0-9]+', str(row.get('rangeNameField') or '').casefold()))
        matched_chassis = len(chassis & tokens)
        return (-matched_chassis, -len(wanted_tokens & tokens), len(tokens - wanted_tokens))
    return sorted(models, key=rank)


def _vin_body_models(models,wanted):
    """Keep the decoded body when scanning VIN-declared model generations."""
    label=_plain(wanted)
    body=bool(re.search(r'\b(?:variant|avant|touring|break|estate|kombi)\b',label))
    ranked=_rank_standard_models(models,wanted)
    if body:
        same=[m for m in ranked if re.search(r'\b(?:variant|avant|touring|break|estate|kombi)\b',_plain(m.get('rangeNameField')))]
        if same:return same
    return ranked


async def _standard_vin_types(ws, identification: dict, wanted_model: str,
                              call_id: int = 50, *, expected_vin=None) -> list[dict]:
    """Complete a VIN decode through AutoTotal's standard catalogue.

    Some VINs return the exact OE/Laximo vehicle plus TecDoc brand/models, but
    omit ``types`` until the decoded model is selected in Catalog standard.
    """
    td_catalog = identification.get("td_catalog") or {}
    models = td_catalog.get("models") or []
    if not models:
        return []
    ranked = _rank_standard_models(models, wanted_model)
    selected_model = ranked[0] if ranked else None
    model_id = str((selected_model or {}).get("rangeIdField") or "")
    link = str(identification.get("link") or "")
    if not model_id or not link:
        return []
    brands=td_catalog.get('brands') or []
    if expected_vin and len(brands)==1 and brands[0].get('makeIdField'):
        # Verified native vinSearch('model') contract. getTypes(modelID) is a
        # separate legacy catalogue, and window.td is a boot-time snapshot.
        payload=dict(vin=expected_vin,brand=brands[0]['makeIdField'],model=int(model_id),type=0,return_car=0)
        expr="(async()=>{const post=%s;return JSON.stringify((await post('/search/searchVin',%s)).data?.result?.td_catalog?.types||[]);})()"%(_post_helper_js(),json.dumps(payload))
        try:
            rows=_json_value(await _evaluate(ws,call_id,expr,True),[])
            if isinstance(rows,list) and rows and all(isinstance(r,dict) and r.get('typeIdField') for r in rows):return rows
        except Exception:pass
    standard_url = link.replace("#/graphics", "#/standard")
    await _evaluate(ws, call_id, f"location.href={json.dumps(standard_url)}; true")
    await asyncio.sleep(2.5)
    selection = """(()=>{
      const modelId=%s;
      const select=[...document.querySelectorAll('select')]
        .find(node=>[...node.options].some(option=>option.value===modelId));
      if(!select)return false;
      // The visible standard catalogue uses the reactive tecCarData.types.
      // window.td is a boot-time snapshot and does not change with the model.
      const components=[...new Set([...document.querySelectorAll('*')].map(n=>n.__vue__).filter(Boolean))];
      const owner=components.find(v=>typeof v.vinSearch==='function' &&
        Array.isArray(v.tecCarData?.models) && v.tecCarData.models.some(m=>String(m.rangeIdField)===modelId));
      const read=()=>owner?.tecCarData?.types||window.td?.types||[];
      const previousTypes=JSON.stringify(read());
      const changed=select.value!==modelId;
      window.__albatrosTypeRead={owner,modelId,changed};
      select.value=modelId;
      select.dispatchEvent(new Event('input',{bubbles:true}));
      select.dispatchEvent(new Event('change',{bubbles:true}));
      return {changed,previousTypes,reactive:!!owner};
    })()""" % json.dumps(model_id)
    selection_state = await _evaluate(ws, call_id + 1, selection, True)
    if not selection_state:
        return []
    fresh_types = ''
    if isinstance(selection_state, dict) and selection_state.get('changed'):
        fresh_types = ' && JSON.stringify(types) !== ' + json.dumps(selection_state['previousTypes'])
    try:
        raw = await _wait_value(
            ws,
            "(()=>{const probe=window.__albatrosTypeRead;const types=probe?.owner?.tecCarData?.types||(!probe?.changed?window.td?.types:null);return Array.isArray(types) && types.length " + fresh_types +
            "? JSON.stringify(types) : '';})()",
            15,
        )
        return _json_value(raw, [])
    except (RuntimeError, ValueError):
        return []


def _catalogue_name(value):
    # Dropping accented letters changed "frână" into "frn". Preserve their
    # base letters, and ignore grammatical connectors rather than components.
    value=unicodedata.normalize('NFKD',str(value or '').casefold()).encode('ascii','ignore').decode('ascii')
    return ''.join(w for w in re.findall(r'[a-z0-9]+',value) if w not in {'de','din','pentru','al','ale','a','si','cu'})


def _catalogue_ranked(rows,wanted):
    wanted_norm=_catalogue_name(wanted);ranked=[]
    if not wanted_norm:return []
    for ident,label in rows:
        candidate=_catalogue_name(label)
        if not candidate:continue
        cabin='filtru' in wanted_norm and 'habitaclu' in wanted_norm and 'filtru' in candidate and 'habitaclu' in candidate
        if wanted_norm==candidate:score=(0,0)
        elif wanted_norm in candidate:score=(1 if candidate.startswith(wanted_norm) else 2,len(candidate)-len(wanted_norm))
        elif candidate in wanted_norm:score=(3,len(wanted_norm)-len(candidate))
        elif cabin:score=(4,abs(len(candidate)-len(wanted_norm)))
        else:continue
        ranked.append((score,ident))
    return ranked


def _catalogue_choice(rows,wanted):
    ranked=_catalogue_ranked(rows,wanted)
    if not ranked:return None
    best=min(score for score,ident in ranked)
    matches={ident for score,ident in ranked if score==best}
    return next(iter(matches)) if len(matches)==1 else None


def _find_category(categs: list[dict], wanted: str) -> tuple[str, str] | None:
    rows=[];roots={};depths={}
    def walk(nodes,root,depth=1):
        for node in nodes or []:
            if not isinstance(node,dict):continue
            ident=str(node.get('i') or '')
            if ident:
                rows.append((ident,node.get('t') or ''))
                roots.setdefault(ident,root)
                depths[ident]=min(depth,depths.get(ident,depth))
            walk(node.get('c') or [],root,depth+1)
    for parent in categs or []:
        if not isinstance(parent,dict):continue
        root=str(parent.get('i') or '')
        walk(parent.get('c') or [],root)
    ranked=_catalogue_ranked(rows,wanted)
    if not ranked:return None
    best=min(score for score,ident in ranked)
    matches={ident for score,ident in ranked if score==best}
    # Prefer the existing direct navigation when an equally named category is
    # repeated deeper in another branch. This does not resolve article variants.
    depth=min(depths[ident] for ident in matches)
    matches={ident for ident in matches if depths[ident]==depth}
    found=next(iter(matches)) if len(matches)==1 else None
    return (roots[found],found) if found else None


def _primary_component_title(requested,title):
    """An accessory mentioning the component is not that primary component."""
    wanted=_plain(requested);label=_plain(title)
    if 'placut' in wanted and 'senzor' not in wanted:
        primary=re.search(r'placut',label)
        accessory=re.search(r'senzor|indicator|contact|(?:set|kit)\s+(?:de\s+)?montaj',label)
        if primary and accessory and accessory.start()<primary.start():return False
    if 'disc' in wanted and 'fran' in wanted:
        primary=re.search(r'disc',label)
        accessory=re.search(r'aparatoare|protector|surub|butuc|senzor|(?:set|kit)\s+(?:de\s+)?montaj',label)
        if primary and accessory and accessory.start()<primary.start():return False
    return True


def _history_search_candidates(vehicle_context: dict, query: str) -> list[dict]:
    """Exact fitted codes are the safest completion path for vehicles in DSM."""
    from transmission_service_policy import engine_service_requested
    query = expand_technical_request(query)
    text = query.casefold()
    is_revision = engine_service_requested(query) and any(token in text for token in ("revizie", "filtre", "filtru", "ulei"))
    if not is_revision:
        return []
    rows = []
    for part in vehicle_context.get("_history_parts") or []:
        rows.append({
            "requested_item": part.get("requested_item") or part.get("catalog_name") or "Piesă",
            "description": part.get("catalog_name") or part.get("requested_item") or part.get("part_code"),
            "manufacturer_ref": part.get("part_code"),
            "brand": part.get("brand"),
            "quantity": part.get("quantity") or 1,
            "pack_liters": part.get("pack_liters"),
            "history_exact_code": True,
        })
    for part in vehicle_context.get("_dsm_history_parts") or []:
        name = str(part.get("name") or "")
        normalized = re.sub(r"[^a-z0-9]", "", name.casefold())
        if (("surub" in normalized or "buson" in normalized)
                and ("golire" in normalized or "baieulei" in normalized)):
            rows.append({
                "requested_item": "bușon baie ulei",
                "description": name or "Bușon baie ulei",
                "manufacturer_ref": part.get("code"),
                "brand": part.get("manufacturer"),
                "quantity": part.get("quantity") or 1,
                "history_exact_code": True,
            })
    unique, seen = [], set()
    for row in rows:
        key = re.sub(r"[^A-Z0-9]", "", str(row.get("manufacturer_ref") or "").upper())
        if not key or key in seen or not row.get("brand"):
            continue
        seen.add(key)
        unique.append(row)
    return unique


def _revision_product_kind(value: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]", "", ascii_text.casefold())
    if 'placut' in text and 'senzor' not in text:
        return 'brake_pads_rear' if 'spate' in text else 'brake_pads'
    if 'disc' in text and 'fran' in text:
        return 'brake_discs_rear' if 'spate' in text else 'brake_discs_front'
    if "filtru" in text and "ulei" in text:
        return "oil_filter"
    if "filtru" in text and any(x in text for x in ("habitaclu", "polen", "cabina")):
        return "cabin_filter"
    if "filtru" in text and any(x in text for x in ("combustibil", "motorina", "carburant")):
        return "fuel_filter"
    if "filtru" in text and "aer" in text:
        return "air_filter"
    if any(x in text for x in ("buson", "surub")) and any(x in text for x in ("golire", "baieulei")):
        return "oil_drain_plug"
    if "ulei" in text and not any(x in text for x in ("cutie", "cutia", "transmis", "diferential", "haldex", "transfer", "grup")):
        return "engine_oil"
    if "kit" in text and "curea" in text and any(x in text for x in ("accesor", "acessor", "caneluri")):
        return "accessory_belt_kit"
    if "pompa" in text and "apa" in text:
        return "water_pump"
    if "curea" in text and any(x in text for x in ("accesor", "acessor", "agregat", "auxiliar")):
        if any(x in text for x in ("intinz", "tension")):
            return "accessory_belt_tensioner"
        if any(x in text for x in ("rola", "ghidare", "conducatoare")):
            return "accessory_belt_roller"
        return "accessory_belt"
    return ""


def _required_product_kinds(query: str) -> set[str]:
    from transmission_service_policy import engine_service_requested
    query = expand_technical_request(query)
    plain = unicodedata.normalize("NFKD", str(query or "").casefold()).encode("ascii", "ignore").decode("ascii")
    required: set[str] = set()
    for target in _oe_vin_targets(query):
        kind = _revision_product_kind(target['requested_item'])
        if kind in {'brake_pads', 'brake_pads_rear', 'brake_discs_front', 'brake_discs_rear'}:
            required.add(kind)
    if engine_service_requested(query) and any(token in plain for token in ("revizie", "filtre", "filtru", "ulei")):
        required.update({"oil_filter", "air_filter", "cabin_filter", "fuel_filter", "engine_oil", "oil_drain_plug"})
    if "kit" in plain and "curea" in plain and any(
            token in plain for token in ("accesor", "acessor", "agregat", "auxiliar")):
        required.update({
            "accessory_belt", "accessory_belt_roller",
            "accessory_belt_tensioner", "water_pump",
        })
    return required


def _normalize_oil_requirements(data):
    result = dict(data or {})
    options = []
    for option in result.get('engine_oil_options') or []:
        if not isinstance(option, dict):
            continue
        normalized = dict(option)
        for field in ('classifications', 'grades'):
            normalized[field] = [dict(row) if isinstance(row,dict) else {'value':str(row)}
                                 for row in option.get(field) or [] if row]
        for row in normalized['grades']:
            row['sae_grade']=_sae_grade(row.get('value'))
        options.append(normalized)
    result['engine_oil_options'] = options
    return result


def _sae_grade(value):
    match=re.search(r'\b(\d{1,2})\s*W\s*[- ]?\s*(\d{2})\b',str(value or ''),re.I)
    return match.group(1)+'W-'+match.group(2) if match else ''


def _confirmed_oil_requirements(request_id, vin):
    for folder in ('tecrmi_output', 'technician_output'):
        try:
            data = json.loads((DATA_DIR / folder / f'request_{request_id}_labour.json').read_text(encoding='utf-8'))
            if str(data.get('vin') or '').upper() != str(vin).upper():
                continue
            if data.get('status') not in {'ready', 'needs_verification'}:
                continue
            if data.get('engine_oil_options') and float(data.get('engine_oil_liters') or 0) > 0:
                return _normalize_oil_requirements({'engine_capacity': {'value': data['engine_oil_liters']},
                        'engine_oil_options': data['engine_oil_options'],
                        'requirements_source': data.get('source')})
        except (OSError, ValueError, TypeError):
            continue
    return {}


async def _engine_oil_requirements(ws, type_id: str, call_id: int, request_id=None, vin='') -> dict:
    """Read the VIN-selected engine capacity and oil approvals from AutoTotal."""
    expression = """(async()=>{const post=%s;return JSON.stringify((await post('/car/capacitati-umplere',{typeID:%s})).data?.result?.engOil||{});})()""" % (_post_helper_js(), json.dumps(str(type_id)))
    try:
        requirements = _json_value(await _evaluate(ws, call_id, expression, True), {})
        if requirements.get('engine_oil_options'):
            return _normalize_oil_requirements(requirements)
    except Exception:
        pass
    return _confirmed_oil_requirements(request_id, vin) if request_id is not None else {}


def _choose_engine_oil_card(cards: list[dict], requirements: dict) -> dict | None:
    """Choose a live oil card matching the OE approval and viscosity."""
    requirements = _normalize_oil_requirements(requirements)
    from original_oil_policy import is_original_engine_oil, original_oil_brands
    capacity = float((requirements.get("engine_capacity") or {}).get("value") or 0)
    options = requirements.get("engine_oil_options") or []
    approvals = [
        str(row.get("value") or "").upper()
        for option in options for row in option.get("classifications") or []
        if row.get("value")
    ]
    grades = [
        _sae_grade(row.get("value"))
        for option in options for row in option.get("grades") or []
        if row.get("value")
    ]
    if capacity <= 0 or not grades or not approvals:
        return None

    def approval_matches(compact: str, token: str) -> bool:
        if token in compact:
            return True
        prefix = "".join(re.findall(r"[A-Z]+", token))
        digits = "".join(re.findall(r"\d+", token))
        # Catalogue cards commonly abbreviate "VW 504.00 / 507.00" and omit
        # the second VW prefix while still declaring both approvals.
        return bool(prefix and digits and prefix in compact and digits in compact)
    candidates = []
    for card in cards:
        title = str(card.get("title") or "").strip()
        text = str(card.get("text") or "")
        match_text=_plain(text)
        compact = re.sub(r"[^A-Z0-9]", "", (title + " " + text).upper())
        paired=[]
        for option in options:
            option_grades=[_sae_grade(r.get('value')) for r in option.get('grades') or []]
            option_approvals=[str(r.get('value') or '').upper() for r in option.get('classifications') or []]
            for candidate_grade in option_grades:
                if not candidate_grade or re.sub('[^A-Z0-9]','',candidate_grade) not in compact:continue
                matching=[a for a in option_approvals if approval_matches(compact,re.sub('[^A-Z0-9]','',a))]
                if matching:paired.append((candidate_grade,matching,option))
        if not paired:continue
        grade,matched_approvals,matched_option=paired[0]
        pack_match = re.search(r"Ambalare:\s*([0-9]+(?:[.,][0-9]+)?)\s*L", match_text, re.I)
        price_match = re.search(r"Pret vanzare \(cu TVA\)\s*([0-9]+(?:[.,][0-9]{1,2})?)", match_text, re.I)
        if not pack_match or not price_match:
            continue
        pack = float(pack_match.group(1).replace(",", "."))
        price = float(price_match.group(1).replace(",", "."))
        if pack <= 0 or pack > 20:
            continue
        quantity = max(1, math.ceil(capacity / pack))
        left = title.split("|", 1)[0].strip()
        code_match = re.search(r"\bOIL\s+(.+)$", left, re.I)
        code = (code_match.group(1).strip() if code_match else left.split()[-1])
        native_oe=_autototal_oe_card_identity(title)
        if native_oe:code=native_oe['manufacturer_ref']
        upper_card = (title + " " + text).upper()
        brand = next((value for value in ENGINE_OIL_BRANDS if value in upper_card), "")
        oe_brand = str(requirements.get('oe_brand') or '').upper().strip()
        if native_oe:brand=native_oe['brand']
        # Manufacturer must be in the card heading, not just in an approval
        # printed in the description of an aftermarket oil.
        if oe_brand and re.search(r'^(?:OE\s+)?' + re.escape(oe_brand) + r'\b', left.upper()):
            brand = oe_brand
        else:
            brand = next((name for name in original_oil_brands(oe_brand)
                          if re.search(r'^(?:OE\s+)?' + re.escape(name) + r'\b', left.upper())), brand)
        if not is_original_engine_oil({'title': title, 'brand': brand}, oe_brand):
            continue
        # The catalogue sometimes lists Havoline under either the TEXACO or
        # HAVOLINE name.  Keep one stable display brand for the adviser.
        if brand == "HAVOLINE":
            brand = "TEXACO HAVOLINE"
        if not brand:
            continue
        delivery = re.search(r"(Comanda (?:ajunge|express)[^\n]+|Verifica disponibilitatea)", text, re.I)
        candidates.append({
            "requested_item": "ulei motor",
            "description": title,
            "manufacturer_ref": code,
            "supplier_code": f"AT-OIL-{re.sub(r'[^A-Z0-9]', '', code.upper())}",
            "brand": brand,
            "price_ron": price,
            "price": f"{price:.2f} RON".replace(".", ","),
            "availability": delivery.group(1).strip() if delivery else "Disponibilitate afișată în AutoTotal",
            "quantity": quantity,
            "unit": "ambalaj",
            "quantity_confirmed": True,
            "unit_confirmed": True,
            "quantity_source": "TecRMI engine_capacity.value / AutoTotal explicit Ambalare L; rounded up packs",
            "technical_quantity_unit": "l",
            "pack_liters": pack,
            "technical_liters": capacity,
            "offered_liters": round(quantity * pack, 2),
            "oil_specification": " / ".join(matched_approvals) + f" · SAE {grade}",
            "matched_oil_option": matched_option,
            "requires_human_review": bool(matched_option.get('qualifiers') or matched_option.get('qualifierCollectionField') or (matched_option.get('temperature') or {}).get('range')),
            "verified_from_tecrmi": True,
            "source": "AutoTotal Uleiuri — normă verificată TecRMI",
            "product_url": card.get("url") or f"https://www3.eoriginal.ro/uleiuri/#/?filter_v={grade.replace('-', '')}",
            "discovered_by": "Capacitate și normă OE după VIN",
        })
    if not candidates:
        return None
    brand_rank = {"CASTROL": 0, "MOTUL": 1, "TEXACO": 2, "TEXACO HAVOLINE": 2}
    return min(candidates, key=lambda row: (
        row["offered_liters"] - capacity,
        brand_rank.get(row["brand"], 99),
        row["price_ron"] * row["quantity"],
        row["pack_liters"],
    ))


async def _discover_engine_oil(ws, requirements: dict, call_id: int) -> list[dict]:
    """Read live price cards for paired SAE/approval options, bounded in time."""
    requirements=_normalize_oil_requirements(requirements)
    options=requirements.get('engine_oil_options') or []
    grades=list(dict.fromkeys(_sae_grade(r.get('value')) for o in options for r in o.get('grades') or [] if _sae_grade(r.get('value'))))
    if not grades:return []
    loop=asyncio.get_running_loop();deadline=loop.time()+37
    expression=r"""(()=>{const cards=[...document.querySelectorAll('.article-card')];return cards.length?JSON.stringify(cards.slice(0,100).map(c=>({text:c.innerText||'',title:c.querySelector('.card-title')?.innerText||'',url:location.href}))):null;})()"""
    async def price_cards(ident,seconds):
        until=min(deadline,loop.time()+seconds)
        while loop.time()<until:
            try:
                rows=_json_value(await _evaluate(ws,ident,expression),[]) or []
                chosen=_choose_engine_oil_card(rows,requirements)
                if chosen:return chosen
            except RuntimeError as exc:
                if not any(w in str(exc).casefold() for w in ('context','navigat','target')):raise
            await asyncio.sleep(.5)
        return None
    for i,grade in enumerate(grades[:3]):
        if loop.time()>=deadline:break
        base_id=call_id+i*100
        url='https://www3.eoriginal.ro/uleiuri/#/?filter_v='+grade.replace('-','')
        await _evaluate(ws,base_id,'location.href='+json.dumps(url)+';true')
        await asyncio.sleep(2)
        chosen=await price_cards(base_id+1,5)
        if chosen:return [chosen]
        # Search only an approval belonging to this same viscosity option.
        paired=[o for o in options if grade in {_sae_grade(r.get('value')) for r in o.get('grades') or []}]
        approval=next((str(r.get('value') or '') for o in paired for r in o.get('classifications') or [] if r.get('value')),'')
        search=' '.join(str(v) for v in (requirements.get('oe_brand'),grade,approval) if v)
        if not search or loop.time()>=deadline:continue
        script="""(async()=>{const post=%s;const r=await post('/search/doSearch',{search:%s,searchType:0,section:section,ref:'robot-oil',autoSelection:1,useAiSearch:false});const x=r?.data?.result||{};const target=[r?.data?.redirect,x.result,x.redirect].find(v=>typeof v==='string'&&v.startsWith('https://www3.eoriginal.ro/'));if(target)location.href=target;return target||'';})()"""%(_post_helper_js(),json.dumps(search))
        try:
            target=await _evaluate(ws,base_id+20,script,True)
            if target:
                await asyncio.sleep(2)
                chosen=await price_cards(base_id+21,5)
                if chosen:return [chosen]
        except Exception:
            continue
    return []


async def _discover_known_preferred_engine_oil(ws, requirements: dict, call_id: int) -> list[dict]:
    """Exact SKU fallback for an approved oil when brand search has no cards."""
    capacity = float((requirements.get("engine_capacity") or {}).get("value") or 0)
    options = requirements.get("engine_oil_options") or []
    approvals = [str(row.get("value") or "").upper()
                 for option in options for row in option.get("classifications") or []]
    grades = [str(row.get("value") or "").upper().replace(" ", "")
              for option in options for row in option.get("grades") or []]
    compact_approvals = {re.sub(r"[^A-Z0-9]", "", value) for value in approvals}
    if capacity <= 0 or "VW50700" not in compact_approvals or "5W-30" not in grades:
        return []
    rounded_liters = max(1, math.ceil(capacity))
    use_five_liter_pack = rounded_liters % 5 == 0
    pack_liters = 5.0 if use_five_liter_pack else 1.0
    code = "CG530LL/5" if use_five_liter_pack else "CG530LL/1"
    candidate = {
        "requested_item": "ulei motor",
        "description": f"Castrol EDGE 5W-30 Long Life {pack_liters:g}L",
        "manufacturer_ref": code,
        "brand": "CASTROL",
        "quantity": max(1, rounded_liters // int(pack_liters)),
        "pack_liters": pack_liters,
        "technical_liters": capacity,
        "oil_specification": " / ".join(approvals) + " · SAE 5W-30",
        "verified_from_tecrmi": True,
        "history_exact_code": True,
    }
    found = await _search_code(ws, candidate, call_id)
    if not found:
        return []
    found["offered_liters"] = float(candidate["quantity"] * pack_liters)
    found["source"] = "AutoTotal — cod exact ulei aprobat, normă verificată TecRMI"
    found["discovered_by"] = "Normă VW 507.00 și cod exact Castrol EDGE Long Life"
    return [found]


async def _discover_standard_product(ws, item: dict, type_id: str, catalog: dict,
                                     base_url: str, call_id: int) -> list[dict]:
    identification_only=item.get('identification_only') is True
    category_search = item.get("category_search") or item["search"]
    searches=[category_search]+(item.get('catalogue_aliases') or [])
    diag=dict(requested_item=item['requested_item'],searches=searches,status='category_not_found')
    if identification_only:item['_lookup_diagnostic']=diag
    found=next((v for term in searches if (v:=_find_category(catalog.get('categs') or [],term))),None)
    if not found:
        return []
    main_category, category = found
    diag.update(main_category=main_category,category=category,status='group_not_found')
    sub_script = """(async()=>{
      const post=%s;
      const r=await post('/car/getSubCategs',{typeID:%s,categ:%s});
      return JSON.stringify(r?.data?.result||{});
    })()""" % (_post_helper_js(), json.dumps(str(type_id)), json.dumps(category))
    groups = _json_value(await _evaluate(ws, call_id, sub_script, True), {})
    source_ids={str(i) for i in item.get('source_generic_ids') or []}
    eligible=[(str(k),v) for k,v in groups.items() if not source_ids or str(k) in source_ids]
    group_id=next((v for term in [item.get('group_search') or item['search']]+(item.get('catalogue_aliases') or []) if (v:=_catalogue_choice(eligible,term))),None)
    if not group_id and source_ids and len(eligible)==1:group_id=eligible[0][0]
    if not group_id:
        return []
    diag.update(generic_article_id=group_id,available_group_count=len(groups),status='no_matching_cards')
    url = f"{base_url}#/standard?ti={type_id}&mcat={main_category}&cat={category}&gr={group_id}"
    await _evaluate(ws, call_id + 1, f"location.href={json.dumps(url)}; true")
    await asyncio.sleep(2)
    cards_expression = r"""(() => {
      const wanted=new RegExp(%s,'i');
      const plain=s=>(s||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'');
      const label=s=>plain(s).replace(/\bde\b/gi,' ');
      const cards=[...document.querySelectorAll('.article-card')]
        .filter(c=>wanted.test(label(c.querySelector('.card-title')?.innerText||'')) &&
          (__IDENTIFICATION_ONLY__ || /Pret vanzare \(cu TVA\)\s*[0-9]/i.test(plain(c.innerText||''))));
      return cards.length ? JSON.stringify(cards.slice(0,60).map(c=>({
        text:c.innerText,title:c.querySelector('.card-title')?.innerText||'',url:location.href
      }))) : '';
    })()""" % json.dumps(item["kind"])
    cards_expression=cards_expression.replace('__IDENTIFICATION_ONLY__','true' if identification_only else 'false')
    try:
        cards = _json_value(await _wait_value(ws, cards_expression, 25), [])
    except RuntimeError:
        if not identification_only:return []
        cards=[]
    kind = re.compile(item["kind"], re.I)
    preferred = []
    diag['cards_read']=len(cards)
    if identification_only:
        structured=[r for r in item.get('native_articles') or []
                    if r.get('source_generic_article_id')==group_id and r.get('source_type_id')==str(type_id)]
        diag['structured_articles_available']=len(structured)
        # Native responses include articles that the UI has not paginated into
        # visible cards. Codes and brands remain those returned by the source.
        cards.extend(dict(title=r['brand']+' '+r['code']+' | '+re.sub(r'[^\w\s]',' ',r['name']),text=r['name'],url=url) for r in structured)
    for card in cards:
        head = (card.get("title") or (card.get("text") or "").splitlines()[0]).strip()
        upper = head.upper()
        allowed_brands = item.get("brands") or FILTER_BRANDS
        brand = next((name for name in allowed_brands if name in upper.replace("Ö", "O")), None)
        native=[]
        if identification_only:
            from quote_test_articles import key as article_key
            native=[r for r in item.get('native_articles') or [] if article_key(head.split('|')[0]).startswith(article_key(r['brand'])+article_key(r['code']))]
            unique={(article_key(r['code']),article_key(r['brand'])) for r in native}
            if len(unique)==1:brand=native[-1]['brand']
        if not brand or not kind.search(re.sub(r'\bde\b',' ',_plain(upper)).upper()):
            continue
        if identification_only and not _primary_component_title(item['requested_item'],head):
            continue
        price_match = re.search(r"Pret vanzare \(cu TVA\)\s*([0-9]+(?:[.,][0-9]{1,2})?)", _plain(card.get("text") or ""), re.I)
        if not price_match and not identification_only:
            continue
        left = head.split("|")[0].strip()
        rest = left
        for prefix in BRAND_PREFIXES.get(brand, (brand,)):
            rest = re.sub(r"^" + re.escape(prefix) + r"\s+", "", rest, flags=re.I)
        code = re.sub(r"\s*\([^)]*\).*", "", rest).strip()
        if not code:
            continue
        if identification_only and len(native)==1:code=native[0]['code']
        price = float(price_match.group(1).replace(",", ".")) if price_match else None
        delivery = re.search(r"(Comanda ajunge[^\n]+|Comanda express[^\n]+|Verifica disponibilitatea)",
                             card.get("text") or "", re.I)
        preferred.append({
            "requested_item": item["requested_item"],
            "description": item["requested_item"],
            "manufacturer_ref": code,
            "supplier_code": f"AT-{brand}-{re.sub(r'[^A-Z0-9]', '', code.upper())}",
            "brand": brand,
            "price_ron": price,
            "price": f"{price:.2f} RON".replace(".", ",") if price is not None else None,
            "price_status": "available" if price is not None else "unavailable",
            "availability": delivery.group(1).strip() if delivery else "Disponibilitate afișată în AutoTotal",
            "quantity": 1,
            "source": "AutoTotal",
            "product_url": card.get("url") or url,
            "discovered_by": "AutoTotal VIN + catalog standard",
            "generic_article_id": group_id,
            "generic_article_label": groups.get(group_id),
            "work_category_link_verified": bool(source_ids and group_id in source_ids),
        })
    # Keep every preferred-brand alternative visible for human verification.
    # Similar vehicles can legitimately have multiple codes in the same group.
    diag.update(status='articles_identified' if preferred else 'cards_rejected',identified_count=len(preferred))
    return sorted(preferred, key=lambda p: (p["price_ron"] is None,p["price_ron"] or 0, p["brand"], p["manufacturer_ref"]))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        saved_query = str(data.get("query") or "").strip()
        # Wait for the complete Inter Cars result. Reading a RUNNING file here
        # races with the extension and can price only the first code written.
        if data.get("status") != "ready" or (saved_query and saved_query != query.strip()):
            return []
        return [p for p in data.get("products") or [] if p.get("manufacturer_ref")]
    except (OSError, ValueError, TypeError):
        return []


async def _search_code(ws, candidate: dict, call_id: int) -> dict | None:
    code = str(candidate.get("manufacturer_ref") or "").strip()
    brand = str(candidate.get("brand") or "").strip()
    if not code or not brand:
        return None
    await _evaluate(ws, call_id, "location.href='https://www3.eoriginal.ro/#/'; true")
    await asyncio.sleep(1.5)
    await _wait_value(ws, "document.readyState === 'complete' && typeof section !== 'undefined'", 20)
    script = """(async () => {
      const post=%s;
      const response=await post('/search/doSearch',{
        search:%s,searchType:0,section:section,ref:'robot',autoSelection:1,useAiSearch:false
      });
      const result=response?.data?.result||{};
      const target=[response?.data?.redirect,result.result,result.redirect]
        .find(value=>typeof value==='string' && value.startsWith('http'))||'';
      if(!target) return '';
      location.href=target; return target;
    })()""" % (_post_helper_js(), json.dumps(code))
    target = await _evaluate(ws, call_id, script, True)
    if not target:
        return None
    # Cards render first; stock and sale prices arrive in a second request.
    await asyncio.sleep(3)
    cards_expression = """(() => {
      const cards=[...document.querySelectorAll('.article-card')];
      return cards.length ? JSON.stringify(cards.slice(0,40).map(c=>({
        text:c.innerText,title:c.querySelector('.card-title')?.innerText||'',url:location.href
      }))) : '';
    })()"""
    raw_cards = await _wait_value(ws, cards_expression, 18)
    cards = _json_value(raw_cards, [])
    print(f"AUTOTOTAL code={code} brand={brand} cards={len(cards)}", flush=True)
    wanted = re.sub(r"[^A-Z0-9]", "", code.upper())
    wanted_brand = re.sub(r"[^A-Z0-9]", "", brand.upper())
    candidate_kind = _revision_product_kind(candidate.get("requested_item") or candidate.get("description"))

    def matches_card(head: str) -> bool:
        displayed = re.sub(r"[^A-Z0-9]", "", head.upper())
        if wanted_brand not in displayed:
            return False
        if wanted in displayed:
            return True
        # Some suppliers store their prefix only in DSM (EL567640), while
        # AutoTotal displays the manufacturer plus 567.640.
        wanted_digits = "".join(re.findall(r"\d+", code))
        if candidate_kind == "oil_drain_plug" and len(wanted_digits) >= 5 and wanted_digits in displayed:
            return True
        if candidate_kind == "engine_oil":
            viscosity = re.search(r"\b(\d{1,2}W[- ]?\d{2})\b", code, re.I)
            pack = float(candidate.get("pack_liters") or 0)
            viscosity_ok = bool(viscosity and re.sub(r"[^A-Z0-9]", "", viscosity.group(1).upper()) in displayed)
            pack_ok = not pack or re.search(rf"\b{pack:g}\s*L\b", head, re.I)
            longlife_ok = ("LL" not in code.upper()
                           or "LONGLIFE" in displayed or "LL" in displayed)
            return viscosity_ok and bool(pack_ok) and longlife_ok
        return False
    matched = None
    for card in cards:
        text = card.get("text") or ""
        head = card.get("title") or (text.splitlines()[0] if text else "")
        if matches_card(head):
            matched = (card, text)
            print(f"AUTOTOTAL matched={head}", flush=True)
            break
    if not matched:
        print(
            "AUTOTOTAL no_exact_match " + json.dumps(
                [str(card.get("title") or "") for card in cards[:10]], ensure_ascii=True
            ),
            flush=True,
        )
        return None
    _, text = matched
    # Prices/stocks are populated after the product cards. Re-read the same
    # matching card until that second request has completed.
    for retry in range(8):
        if re.search(r"Pret vanzare \(cu TVA\)\s*[0-9]", text, re.I):
            break
        await asyncio.sleep(1)
        refreshed = _json_value(await _evaluate(ws, call_id + 200 + retry, cards_expression), [])
        for card in refreshed:
            head = card.get("title") or ""
            if matches_card(head):
                matched = (card, card.get("text") or "")
                text = matched[1]
                break
    price_match = re.search(r"Pret vanzare \(cu TVA\)\s*([0-9]+(?:[.,][0-9]{1,2})?)", text, re.I)
    delivery_match = re.search(r"(Comanda ajunge[^\n]+)", text, re.I)
    quantity_match = re.search(r"\bx\s*(\d+)\b", text, re.I)
    if not price_match:
        print(f"AUTOTOTAL price_missing code={code} text={text[:500]!r}", flush=True)
        return None
    price = float(price_match.group(1).replace(",", "."))
    return {
        "requested_item": candidate.get("requested_item") or "Piesă",
        "brand": brand,
        "description": candidate.get("description") or code,
        "manufacturer_ref": code,
        "supplier_code": f"AT-{brand}-{re.sub(r'[^A-Z0-9]', '', code.upper())}",
        "price_ron": price,
        "price": f"{price:.2f} RON".replace(".", ","),
        "availability": delivery_match.group(1).strip() if delivery_match else "Disponibilitate afișată în AutoTotal",
        "quantity": candidate.get("quantity") or (int(quantity_match.group(1)) if quantity_match else 1),
        "pack_liters": candidate.get("pack_liters"),
        "technical_liters": candidate.get("technical_liters"),
        "oil_specification": candidate.get("oil_specification"),
        "verified_from_tecrmi": bool(candidate.get("verified_from_tecrmi")),
        "source": "AutoTotal",
        "product_url": matched[0].get("url") or "https://www3.eoriginal.ro/",
        "discovered_by": "AutoTotal căutare cod exact din istoricul DSM",
        "dsm_history_match": bool(candidate.get("history_exact_code")),
    }


def _plain(value: str) -> str:
    return unicodedata.normalize("NFKD", str(value or "").casefold()).encode("ascii", "ignore").decode("ascii")


def _canonical_offer_brand(brand: str) -> str:
    value = str(brand or "").strip().upper()
    if value in {"OE", "VW", "VW-AUDI", "VOLKSWAGEN", "AUDI", "SKODA", "SEAT"}:
        return "OE"
    return value


def _oe_option_allowed(candidate: dict, title: str, brand: str) -> bool:
    """Keep only true same-part equivalents suitable for the requested axle/side."""
    wanted = _plain(candidate.get("requested_item"))
    product = _plain(title)
    canonical_brand = _canonical_offer_brand(brand)
    allowed = {_canonical_offer_brand(value) for value in candidate.get("allowed_brands") or ()}
    if allowed and canonical_brand not in allowed:
        return False

    wrong_family = ("set reparatie", "set accesorii", "suport etrier", "piston etrier")
    if "bascul" in wanted:
        if not any(value in product for value in ("bascul", "brat suspensie", "brat transversal")):
            return False
        if any(value in product for value in ("bucsa", "lager", "set reparatie")):
            return False
    if "cap de bara" in wanted and not any(value in product for value in ("cap de bara", "articulatie directie")):
        return False
    if "bieleta bara stabilizatoare" in wanted and not any(
            value in product for value in ("bieleta", "antiruliu", "stabiliz", "swing support")):
        return False
    standalone_pads = any(term in product for term in (
        'placute frana', 'placute de frana', 'brake pads', 'brake pad set',
        'set garnituri frane', 'set garnituri de frana',
        'set garnituri pt.frana cu disc', 'set garnituri pt. frana cu disc'))
    if "placute" in wanted and 'senzor' not in wanted and not standalone_pads:
        return False
    if 'placute' in wanted and re.search(r'\b(?:set\s+)?discuri\s+(?:de\s+)?frana\s+cu\b|\bbrake discs?\s+(?:with|and)\s+(?:brake\s+)?pads', product):
        return False  # Combined disc/pad packages are not standalone pad sets.
    if 'disc' in wanted and 'fran' in wanted and 'placut' not in wanted:
        if not any(value in product for value in ('disc frana','discuri frana','disc de frana','brake disc','brake rotor')):
            return False
        if any(value in product for value in ('protect', 'deflector', 'tabla', 'placa ', 'suport', 'surub', 'placute', 'shield', 'brake pads')):
            return False
    if "curea accesorii" in wanted:
        if "curea transmisie cu caneluri" not in product:
            return False
        if any(value in product for value in ("set curea", "pompa apa", "rola", "intinzator")):
            return False
        # The VIN catalogue supplies the exact belt dimensions (for example
        # 6 DPK X 1817).  Reject visually similar belts from the same generic
        # TecDoc group when their dimensions differ.
        notes = " ".join(str(value) for value in candidate.get("catalog_notes") or ())
        dimension = re.search(r"\b(\d+)\s*DPK\s*X?\s*(\d{3,4})\b", notes, re.I)
        if dimension:
            wanted_dimension = f"{dimension.group(1)}dpk{dimension.group(2)}"
            compact_product = re.sub(r"[^a-z0-9]", "", product)
            if wanted_dimension not in compact_product and "oe " not in product:
                return False
    if "buson baie ulei" in wanted:
        # A search by the VIN-exact OE code may also return sealing rings,
        # repair assortments or unrelated VAG plugs. Keep only the drain plug
        # itself; vehicle-family filtering is applied again in the dashboard.
        vin_oil_pan_plug = (candidate.get('vin_exact') is True
                            and re.search(r'\boil (?:pan|sump)\b', _plain(candidate.get('catalog_unit')))
                            and re.fullmatch(r'screw plug(?: with (?:sealing|gasket) ring)?', product))
        if not vin_oil_pan_plug and not any(value in product for value in (
                "surub de golire", "surub golire", "buson de golire", "buson baie", "surub obturator",
                "oil drain plug", "screw plug, oil sump")):
            return False
    if "filtru aer" in wanted:
        if not any(value in product for value in ("filtru aer", "filtru de aer", "air filter")):
            return False
        if any(value in product for value in ("carcasa", "housing", "capac filtru")):
            return False
    if "filtru ulei" in wanted:
        if not any(value in product for value in ("filtru ulei", "filtru de ulei", "oil filter", "cartus filtru")):
            return False
        if any(value in product for value in ("suport filtru", "capac filtru", "capac corp filtru", "carcasa", "oil filter cover", "set garnituri", "housing")):
            return False
        if any(value in product for value in (
                "inel de etansare", "garnitura", "set sortiment", "trusa")):
            return False
    if "etrier" in wanted:
        if "etrier frana" not in product or any(value in product for value in wrong_family):
            return False
        # Căutarea pornește din codul OE exact după VIN. Unele carduri nu
        # repetă puntea în titlu; respingem doar contradicția explicită.
    if candidate.get("position") == "SPATE" and "fata" in product and "spate" not in product:
        return False
    if candidate.get("position") == "FATA" and "spate" in product and "fata" not in product:
        return False
    if candidate.get("side") == "STANGA" and "dreapta" in product and "stanga" not in product:
        return False
    if candidate.get("side") == "DREAPTA" and "stanga" in product and "dreapta" not in product:
        return False
    return True


def _autototal_oe_card_identity(title: str) -> dict | None:
    """Read the explicit OE maker and part number, not the retailer's name.

    Observed: AUTOTOTAL OE 11318570649 (AUTOTOTAL) | ... - O.E. BMW.
    Aftermarket cards that merely mention a BMW approval are not OE cards.
    """
    makers = (r'BMW|MINI|VOLKSWAGEN|VW|AUDI|SKODA|SEAT|CUPRA|MERCEDES(?:-BENZ)?|'
              r'FORD|RENAULT|DACIA|PEUGEOT|CITROEN|OPEL|FIAT|VOLVO|TOYOTA|LEXUS|'
              r'HONDA|MAZDA|NISSAN|HYUNDAI|KIA|SUZUKI|MITSUBISHI|SUBARU|PORSCHE')
    title = str(title or '').strip().upper()
    header = re.match(r'^AUTOTOTAL\s+OE\s+([A-Z0-9][A-Z0-9 .-]*?)'
                      r'(?:\s*\(AUTOTOTAL\))?\s*\|', title)
    if header:
        maker = re.search(r'\bO\.?\s*E\.?\s+(' + makers + r')(?=$|[\s|,;(])',
                          title.split('|', 1)[1])
        if not maker:
            return None
        manufacturer, reference = maker.group(1), header.group(1)
    else:
        header = re.match(r'^OE\s+(' + makers + r')\s+([A-Z0-9][A-Z0-9 .-]*?)\s*\|', title)
        if not header:
            return None
        manufacturer, reference = header.group(1), header.group(2)
    return {'brand': 'OE ' + manufacturer, 'manufacturer': manufacturer,
            'manufacturer_ref': re.sub(r'[^A-Z0-9]', '', reference)}


def _keep_one_oil_drain_plug(products: list[dict]) -> list[dict]:
    """Offer one VIN/OE-confirmed drain plug, preferring the actual OE item."""
    plugs = [row for row in products if _revision_product_kind(
        row.get("requested_item") or row.get("description")) == "oil_drain_plug"]
    if len(plugs) <= 1:
        return products

    def rank(row: dict) -> tuple:
        brand = _canonical_offer_brand(row.get("brand") or "")
        reference = re.sub(r"[^A-Z0-9]", "", str(row.get("manufacturer_ref") or "").upper())
        oe_code = re.sub(r"[^A-Z0-9]", "", str(row.get("oe_code") or "").upper())
        exact_oe = (brand == "OE" or brand.startswith("OE ")) and reference and reference == oe_code
        available = bool(str(row.get("availability") or "").strip())
        trusted = {"ELRING": 0, "FEBI": 1, "FA1": 2, "METZGER": 3, "TRISCAN": 4, "TOPRAN": 5}
        return (
            0 if exact_oe else 1,
            0 if available else 1,
            trusted.get(str(row.get("brand") or "").upper(), 50),
            float(row.get("price_ron") or 10**9),
        )

    chosen = min(plugs, key=rank)
    return [row for row in products if row not in plugs] + [chosen]


async def _search_oe_code_options(ws, candidate: dict, call_id: int) -> list[dict]:
    """Retry transient catalogue rejections without treating them as no matches."""
    for attempt in range(3):
        try:
            return await _search_oe_code_options_once(ws, candidate, call_id)
        except RuntimeError as exc:
            if attempt == 2 or not any(token in str(exc) for token in ('403', '429', '502', '503', '504')):
                raise
            await asyncio.sleep((4, 10)[attempt])


async def _search_oe_code_options_once(ws, candidate: dict, call_id: int) -> list[dict]:
    """Find priced OE and aftermarket equivalents for one VIN-exact OE code."""
    code = str(candidate.get("oe_code") or candidate.get("manufacturer_ref") or "").strip()
    if not code:
        return []
    await _evaluate(ws, call_id, "location.href='https://www3.eoriginal.ro/#/'; true")
    await asyncio.sleep(1.2)
    await _wait_value(ws, "document.readyState === 'complete' && typeof section !== 'undefined'", 20)
    script = """(async () => {
      const post=%s;
      const response=await post('/search/doSearch',{
        search:%s,searchType:0,section:section,ref:'robot-oe',autoSelection:1,useAiSearch:false
      });
      const result=response?.data?.result||{};
      const target=[response?.data?.redirect,result.result,result.redirect]
        .find(value=>typeof value==='string' && value.startsWith('http'))||'';
      if(!target) return '';
      location.href=target; return target;
    })()""" % (_post_helper_js(), json.dumps(code))
    target = await _evaluate(ws, call_id, script, True)
    if not target:
        return []
    await asyncio.sleep(3)
    cards_expression = """(() => JSON.stringify([...document.querySelectorAll('.article-card')].slice(0,30).map(c=>({
      text:c.innerText||'', title:c.querySelector('.card-title')?.innerText||'', url:location.href
    }))))()"""
    raw = await _wait_value(ws, cards_expression, 18)
    cards = _json_value(raw, [])
    for retry in range(6):
        if cards and any(re.search(r"Pret vanzare \(cu TVA\)\s*[0-9]", row.get("text") or "", re.I)
                         for row in cards):
            break
        await asyncio.sleep(1)
        cards = _json_value(await _evaluate(ws, call_id + 100 + retry, cards_expression), [])

    known_brands = sorted((
        "KAVO PARTS", "MANN-FILTER", "LEMFORDER", "JAPANPARTS", "BILSTEIN",
        "HARTWINN", "MONROE", "SACHS", "MEYLE", "SKODA", "SEAT", "VOLKSWAGEN",
        "VW-AUDI", "TEXTAR", "AUDI", "OE", "TRW", "DELPHI", "FEBI", "SNR", "KYB", "BOGE", "PURFLUX", "BOSCH", "MAHLE",
    ), key=len, reverse=True)
    wanted_item = str(candidate.get("requested_item") or "Piesă OE")
    wanted_norm = unicodedata.normalize("NFKD", wanted_item.casefold()).encode("ascii", "ignore").decode("ascii")
    options = []
    for card in cards:
        title = str(card.get("title") or "").strip()
        text = str(card.get("text") or "")
        title_norm = unicodedata.normalize("NFKD", title.casefold()).encode("ascii", "ignore").decode("ascii")
        if "amortizor" in wanted_norm and "amortiz" not in title_norm:
            continue
        if "protectie" in wanted_norm and not any(x in title_norm for x in ("burduf", "protect", "tampon", "kit")):
            continue
        if "rulment" in wanted_norm and not any(x in title_norm for x in ("rulment", "flansa", "suport")):
            continue
        price_match = re.search(r"Pret vanzare \(cu TVA\)\s*([0-9]+(?:[.,][0-9]{1,2})?)", text, re.I)
        if not price_match:
            continue
        upper_title = title.upper()
        brand = next((value for value in known_brands if upper_title.startswith(value + " ")), "")
        if not brand:
            brand = upper_title.split(" ", 1)[0]
        if not _oe_option_allowed(candidate, title, brand):
            continue
        display_brand = _canonical_offer_brand(brand)
        left = re.split(r"\s+\(|\s+\|", title, maxsplit=1)[0]
        reference = left[len(brand):].strip() if left.upper().startswith(brand) else left
        oe_identity = _autototal_oe_card_identity(title)
        if oe_identity:
            if oe_identity['manufacturer_ref'] != re.sub(r'[^A-Z0-9]', '', code.upper()):
                continue  # A related kit or a different OE number is not this confirmed code.
            display_brand = oe_identity['brand']
            reference = oe_identity['manufacturer_ref']
        delivery = (re.search(r"(Comanda (?:ajunge|express)[^\n]+|Termen mediu[^\n]+)", text, re.I) or [None, ""])[1]
        price = float(price_match.group(1).replace(",", "."))
        options.append({
            "requested_item": wanted_item,
            "brand": display_brand,
            "description": title,
            "manufacturer_ref": reference,
            "oe_code": code,
            "supplier_code": f"AT-OE-{re.sub(r'[^A-Z0-9]', '', reference.upper())}",
            "price_ron": price,
            "price": f"{price:.2f} RON".replace(".", ","),
            "availability": delivery.strip() or "Disponibilitate afișată în AutoTotal",
            "quantity": candidate.get("quantity") or 1,
            "position": candidate.get("position"),
            "source_quantity_raw": candidate.get('source_quantity_raw'),
            "quantity_source": candidate.get('quantity_source') or 'unconfirmed_default',
            "quantity_confirmed": False,
            "unit_confirmed": False,
            "side": candidate.get("side"),
            "source": "AutoTotal — echivalență după cod OE/VIN",
            "product_url": card.get("url") or target,
            "discovered_by": f"Cod OE {code} decodat după VIN",
            "vin_exact_oe_cross_reference": True,
            "identification_confidence": "VIN_OE_CROSS_REFERENCE",
            "requires_human_review": bool(candidate.get("requires_human_review")),
            "catalog_notes": list(candidate.get("catalog_notes") or []),
        })
    return options


async def resolve_power_in_haynes(context, vehicle: dict) -> dict:
    pages = [p for p in context.pages if "workshopdata.com" in p.url]
    page = pages[0] if pages else await context.new_page()
    await page.goto("https://www.workshopdata.com/touch/site/layout/makesOverview",
                    wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)
    if "wsdLogin" in page.url or await page.get_by_text("Login name:", exact=False).count():
        return {"status": "login_required", "message": "Autentificare Haynes de rezervă necesară."}

    make = str(vehicle.get("make") or "").strip()
    model = str(vehicle.get("model") or "").strip()
    engine = str(vehicle.get("engine_or_variant") or "").strip().upper()
    if not make or not model or not engine:
        return {"status": "insufficient_vehicle_data", "message": "Lipsesc marca, modelul sau codul motor."}

    make_link = page.get_by_text(make, exact=True)
    if not await make_link.count() and make == "VW":
        make_link = page.get_by_text("VOLKSWAGEN", exact=True)
    if not await make_link.count():
        return {"status": "make_not_found", "message": f"Marca {make} nu a fost găsită în Haynes."}
    await make_link.last.click()
    await page.wait_for_timeout(1200)

    model_link = page.get_by_text(model, exact=True)
    if not await model_link.count():
        model_link = page.get_by_text(re.compile(re.escape(model), re.I))
    if not await model_link.count():
        return {"status": "model_not_found", "message": f"Modelul {model} nu a fost găsit în Haynes."}
    await model_link.last.click()
    await page.wait_for_timeout(1200)

    rows = page.locator("tr").filter(has_text=engine)
    row_texts = [await rows.nth(i).inner_text() for i in range(min(await rows.count(), 20))]
    powers = sorted({int(x) for text in row_texts for x in re.findall(r"(\d{2,3})\s*kW", text, re.I)})
    if len(powers) == 1:
        return {"status": "resolved", "power_kw": powers[0], "engine_code": engine,
                "evidence": row_texts[:5], "message": "Puterea a fost confirmată în Haynes după codul motor."}
    return {"status": "ambiguous", "engine_code": engine, "power_candidates_kw": powers,
            "evidence": row_texts[:5], "message": "Haynes nu a furnizat o singură putere pentru codul motor."}


async def run(request_id: int, vin: str, query: str, output: Path,
              hints_path: Path | None = None, *, identification_only: bool = False) -> None:
    base = {"request_id": request_id, "vin": vin, "query": query,
            "source": "AutoTotal", "products": [],
            "updated_at": datetime.now().isoformat(timespec="seconds")}
    try:
        if not identification_only:
            await ensure_autototal_responsive()
        vehicle_hints = _load_vehicle_hints(request_id, hints_path)
        target = _autototal_target()
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=16_000_000) as ws:
            await _evaluate(ws, 0, "location.href='https://www3.eoriginal.ro/#/'; true")
            await asyncio.sleep(1.5)
            landing_text = str(await _evaluate(
                ws, 1, "document.body ? document.body.innerText.trim() : ''"
            ) or "")
            if re.search(r"\bmentenan(?:ta|ță)\b", landing_text, re.I):
                raise RuntimeError(
                    "AutoTotal este temporar în mentenanță; Inter Cars continuă independent."
                )
            identify = """(async () => {
              const post=%s;
              const response=await post('/search/searchVin',{vin:%s,return_car:1});
              const result=response?.data?.result||{};
              const link=result.car_link||'';
              if(!link) throw new Error('AutoTotal nu a identificat VIN-ul.');
              location.href=link;
              return JSON.stringify({link,td_catalog:result.td_catalog||{},lx_catalog:result.lx_catalog||{}});
            })()""" % (_post_helper_js(), json.dumps(vin))
            identification = _json_value(await _evaluate(ws, 2, identify, True), {})
            await _wait_value(ws, "location.href.includes('/auto/vin/')", 25)
            await asyncio.sleep(1.5)
            text = await _wait_value(ws, "document.body && document.body.innerText", 10)
            vehicle_match = re.search(r"\n(LAND ROVER|ALFA ROMEO|MERCEDES-BENZ|VOLKSWAGEN|VW|AUDI|BMW|FORD|OPEL|RENAULT|DACIA|PEUGEOT|CITROEN|SEAT|SKODA|VOLVO|HYUNDAI|NISSAN|TOYOTA|KIA|HONDA|MAZDA|SUZUKI|FIAT)\s+([^\n\t]+)", text, re.I)
            date_match = re.search(r"\b(\d{2})\.(\d{2})\.(\d{4})\b", text)
            power_match = re.search(r"(?:Putere|Power)\s*:?\s*(\d{2,3})\s*kW", text, re.I)
            lx_rows = list((identification.get("lx_catalog") or {}).values())
            lx_row = lx_rows[0] if lx_rows else {}
            lx_name = str(lx_row.get("name") or "")
            lx_attributes = lx_row.get("attributes") or {}
            engine_attribute = lx_attributes.get("engine") or {}
            aggregates = str(engine_attribute.get("full_value") or engine_attribute.get("value") or "")
            engine_match = re.search(r"\b(\d{3}[.]\d{3})\b", aggregates, re.I)
            if not engine_match:
                engine_match = re.search(r"^\s*([A-Z][A-Z0-9.-]{2,15})\b", aggregates, re.I)
            if not engine_match:
                engine_match = re.search(r"(?:Engine:\s*\d+\s+\d+\s+|ENGINE\s+)([A-Z0-9. -]{3,40})", text, re.I)
            engine_info = lx_attributes.get('engine_info') or {}
            power_info = ' '.join(str(value or '') for value in (
                engine_info.get('full_value'), engine_info.get('value'), aggregates))
            aggregate_power = re.search(r"\b(\d{2,3})\s*kW\b", power_info, re.I)
            manufactured = str((lx_attributes.get('manufactured') or {}).get('value') or '')
            drive_value = str((lx_attributes.get("drive") or {}).get("value") or "")
            vehicle = {
                "make": str(lx_row.get('brand') or (vehicle_match.group(1).strip() if vehicle_match else '')).strip() or None,
                "model": vehicle_match.group(2).strip() if vehicle_match else None,
                "engine_or_variant": (engine_match.group(1).strip() if engine_match else None),
                "year": int(manufactured[:4]) if re.match(r'^\d{4}', manufactured) else (int(date_match.group(3)) if date_match else None),
                "first_registration": ".".join(date_match.groups()) if date_match else None,
                "power_kw": int(power_match.group(1)) if power_match else (
                    int(aggregate_power.group(1)) if aggregate_power else None
                ),
                "url": await _evaluate(ws, 2, "location.href"),
            }
            vehicle['gearbox']=str((lx_attributes.get('transmission') or {}).get('full_value') or (lx_attributes.get('transmission') or {}).get('value') or '')
            vehicle['fuel']=str((lx_attributes.get('fuel') or {}).get('value') or '')
            if not vehicle['year']:
                source_year=re.search(r'\b(19\d{2}|20\d{2})\b',manufactured)
                if source_year:vehicle['year']=int(source_year[1])
            if lx_name and (not vehicle.get("model") or "/" in str(vehicle.get("model"))):
                vehicle["model"] = lx_name
            hint_fields_used = []
            # Keep AutoTotal's independently decoded exact identity. DSM can
            # complete missing fields, but a list of possible DSM engine codes
            # must never overwrite the exact AutoTotal engine selected by VIN.
            for field in ("engine_or_variant", "power_kw", "drivetrain", "displacement_cc", "gearbox", "fuel"):
                if (vehicle.get(field) in (None, "")
                        and vehicle_hints.get(field) not in (None, "")):
                    vehicle[field] = vehicle_hints[field]
                    hint_fields_used.append(field)
            vehicle["dsm_engine_candidates"] = vehicle_hints.get('dsm_engine_candidates') or vehicle_hints.get("engine_or_variant") or ""
            for field in ("make", "model", "year", "first_registration"):
                generic_model = field == "model" and str(vehicle.get(field) or "").strip().casefold() in {"model", "unknown"}
                if (vehicle.get(field) in (None, "") or generic_model) and vehicle_hints.get(field) not in (None, ""):
                    vehicle[field] = vehicle_hints[field]
                    hint_fields_used.append(field)
            vehicle["identity_source"] = (
                "AutoTotal VIN + verificare încrucișată DSM"
                if hint_fields_used else "AutoTotal VIN"
            )
            vehicle["identity_fields_from_dsm"] = hint_fields_used
            # Golf/Variant/4Motion is a model range, not proof of AWD.
            native_drive=_decoded_drivetrain(drive_value)
            if native_drive:
                vehicle['drivetrain']=native_drive
                vehicle['drivetrain_source']='VIN drive attribute'
            complete = all(vehicle.get(k) not in (None, "") for k in ("make", "model", "year", "engine_or_variant", "power_kw"))
            save(output, {**base, "status": "identifying" if identification_only else "searching_parts", "vehicle": vehicle,
                          "message": "AutoTotal identifică varianta exactă pentru manoperă." if identification_only
                          else "AutoTotal a identificat vehiculul și caută independent piesele cerute."})
            types = (identification.get("td_catalog") or {}).get("types") or []
            # AutoTotal can return the OE vehicle immediately while its
            # standard TecDoc catalogue is still loading. Retry the VIN decode
            # and model selection before declaring power/TecRMI unavailable.
            # This is the path that resolves an exact engine code (for example
            # CJCD) to its unique kW value without asking the customer.
            for type_attempt in range(3):
                if types:
                    break
                types = await _standard_vin_types(
                    ws,
                    identification,
                    str(vehicle_hints.get("model") or vehicle.get("model") or lx_name),
                    50 + type_attempt * 20,
                    expected_vin=vin,
                )
                if types or type_attempt == 2:
                    break
                await asyncio.sleep(2.0 + type_attempt)
                refresh_script = """(async () => {
                  const post=%s;
                  const response=await post('/search/searchVin',{vin:%s,return_car:1});
                  const result=response?.data?.result||{};
                  return JSON.stringify({link:result.car_link||'',td_catalog:result.td_catalog||{},lx_catalog:result.lx_catalog||{}});
                })()""" % (_post_helper_js(), json.dumps(vin))
                refreshed = _json_value(
                    await _evaluate(ws, 70 + type_attempt, refresh_script, True), {}
                )
                if refreshed.get("link"):
                    identification = refreshed
            if identification_only and not types:
                model_rows=(identification.get('td_catalog') or {}).get('models') or []
                wanted=str(vehicle_hints.get('model') or vehicle.get('model') or lx_name)
                ranked=_vin_body_models(model_rows,wanted)
                first=(_rank_standard_models(model_rows,wanted) or [{}])[0].get('rangeIdField')
                collected={}
                for j,model_row in enumerate([m for m in ranked if m.get('rangeIdField')!=first][:2]):
                    source={**identification,'td_catalog':{**(identification.get('td_catalog') or {}),'models':[model_row]}}
                    for row in await _standard_vin_types(ws,source,wanted,110+j*20,expected_vin=vin):
                        if row.get('typeIdField'):collected[str(row['typeIdField'])]=row
                types=list(collected.values())
            power_resolution = {"status": "not_needed"}
            if types and vehicle.get("engine_or_variant") and vehicle.get("power_kw") in (None, ""):
                power_resolution = _resolve_unique_power_from_types(
                    types, str(vehicle.get("engine_or_variant") or ""), vehicle.get("year")
                )
                if power_resolution.get("status") == "resolved":
                    vehicle["power_kw"] = int(power_resolution["power_kw"])
                    vehicle["power_source"] = power_resolution.get("source")
                    complete = all(vehicle.get(k) not in (None, "") for k in (
                        "make", "model", "year", "engine_or_variant", "power_kw"
                    ))
            if not types:
                if identification_only:
                    save(output, {**base, 'status':'needs_vehicle_data', 'vehicle':vehicle,
                                  'identity_candidates':types,'identity_blocker':'no_native_tecdoc_types',
                                  'message':'AutoTotal nu a identificat tipul TecDoc exact pentru manoperă.'})
                    return
                oe_candidates = await _discover_oe_vin_candidates(ws, identification, vin, query)
                oe_products = []
                for index, candidate in enumerate(oe_candidates):
                    try:
                        oe_products.extend(await _search_oe_code_options(
                            ws, candidate, 900 + index * 200
                        ))
                    except Exception as exc:
                        print(f"AUTOTOTAL OE search failed code={candidate.get('oe_code')}: {exc}", flush=True)
                unique_products, product_keys = [], set()
                for product in oe_products:
                    key = (product.get("requested_item"), product.get("brand"),
                           re.sub(r"[^A-Z0-9]", "", str(product.get("manufacturer_ref") or "").upper()))
                    if key in product_keys:
                        continue
                    product_keys.add(key)
                    unique_products.append(product)
                save(output, {
                    **base,
                    "status": "ready" if unique_products else ("vehicle_ready" if complete else "vehicle_partial"),
                    "vehicle": vehicle,
                    "products": unique_products,
                    "oe_candidates": oe_candidates,
                    "catalog_status": "tecdoc_unavailable",
                    "tecrmi_status": "unavailable",
                    "message": (
                        f"AutoTotal a identificat {len(oe_candidates)} coduri OE după VIN și "
                        f"{len(unique_products)} variante OE/aftermarket cu preț. "
                        "TecRMI rămâne indisponibil pentru acest VIN și nu blochează oferta."
                    ),
                })
                return
            selection_name = " ".join(str(vehicle.get(key) or "") for key in ("make", "model")).strip() or lx_name
            selected_type = _select_vehicle_type(types, selection_name, vehicle.get("engine_or_variant") or "",
                                                 vehicle.get("drivetrain") or "", vehicle.get("year"),
                                                 vehicle.get("power_kw"),displacement_cc=vehicle.get('displacement_cc'),
                                                 gearbox=vehicle.get('gearbox') or '',fuel=vehicle.get('fuel') or '',
                                                 engine_candidates=vehicle.get('dsm_engine_candidates'))
            if identification_only and not selected_type:
                # The first model may be an older generation retained in DSM.
                # Try only other models returned by THIS VIN decode, retaining
                # native body constraints and all distinct type alternatives.
                model_rows=(identification.get('td_catalog') or {}).get('models') or []
                wanted=str(vehicle_hints.get('model') or vehicle.get('model') or lx_name)
                ranked=_vin_body_models(model_rows,wanted)
                first=(_rank_standard_models(model_rows,wanted) or [{}])[0].get('rangeIdField')
                native_types={str(r.get('typeIdField')):r for r in types if r.get('typeIdField')}
                # Re-read even the current model when a cached singleton
                # contradicts native/DSM facts. type=0 requests its full type
                # candidates instead of accepting a stale selected TYP_ID.
                for j,model_row in enumerate(ranked[:3]):
                    source={**identification,'td_catalog':{**(identification.get('td_catalog') or {}),'models':[model_row]}}
                    candidates=await _standard_vin_types(ws,source,wanted,130+j*20,expected_vin=vin)
                    for row in candidates:
                        if row.get('typeIdField'):native_types[str(row['typeIdField'])]=row
                types=list(native_types.values())
                selected_type=_select_vehicle_type(types,selection_name,vehicle.get('engine_or_variant') or '',
                    vehicle.get('drivetrain') or '',vehicle.get('year'),vehicle.get('power_kw'),
                    displacement_cc=vehicle.get('displacement_cc'),gearbox=vehicle.get('gearbox') or '',
                    fuel=vehicle.get('fuel') or '',engine_candidates=vehicle.get('dsm_engine_candidates'))
                vehicle['native_model_scan_count']=min(4,len(ranked))
            if not selected_type or (identification_only and not selected_type.get('typeIdField')):
                if identification_only:
                    save(output, {**base, 'status':'needs_vehicle_data', 'vehicle':vehicle,
                                  'identity_candidates':types,'identity_blocker':'native_tecdoc_type_ambiguous',
                                  'message':'Mai multe variante TecDoc sunt posibile; nu aleg automat o variantă pentru manoperă.'})
                    return
                # An ambiguous TecDoc type must not block the independent
                # VIN-specific OE diagrams. Keep the ambiguity for review.
                oe_candidates = await _discover_oe_vin_candidates(ws, identification, vin, query)
                oe_products = []
                for index, candidate in enumerate(oe_candidates):
                    try:
                        oe_products.extend(await _search_oe_code_options(ws, candidate, 900 + index * 200))
                    except Exception as exc:
                        print(f"AUTOTOTAL OE search failed code={candidate.get('oe_code')}: {exc}", flush=True)
                unique_products, product_keys = [], set()
                for product in oe_products:
                    key = (product.get('requested_item'), product.get('brand'), product.get('manufacturer_ref'))
                    if key not in product_keys:
                        product_keys.add(key)
                        unique_products.append(product)
                save(output, {
                    **base,
                    "status": "partial" if unique_products else ("vehicle_ready" if complete else "vehicle_partial"),
                    "vehicle": vehicle,
                    "products": unique_products,
                    "oe_candidates": oe_candidates,
                    "catalog_status": "variant_needs_confirmation",
                    "tecrmi_status": "unavailable",
                    "power_resolution": power_resolution,
                    "message": (
                        "AutoTotal a identificat VIN-ul, dar mai multe variante TecDoc sunt posibile. "
                        "Căutarea continuă independent în Inter Cars, fără alegere automată riscantă."
                    ),
                })
                return
            type_id = str(selected_type.get("typeIdField"))
            vehicle["autototal_type_id"] = type_id
            vehicle["autototal_type_name"] = selected_type.get("typeNameField")
            selected_identity = str(selected_type.get("typeNameField") or "")
            if re.search(r"\b(?:4WD|AWD|4X4|4MATIC|4MOTION)\b", selected_identity, re.I):
                vehicle["drivetrain"] = "4x4"
            elif re.search(r"\b(?:2WD|4X2|RWD|FWD)\b", selected_identity, re.I):
                vehicle["drivetrain"] = "4x2"
            # Publish the exact TecDoc type immediately. TecRMI depends only
            # on this identity and must not wait for the slower OE/product
            # searches to finish.
            save(output, {
                **base,
                "status": "vehicle_ready",
                "vehicle": vehicle,
                "products": [],
                "catalog_status": "tecdoc_vehicle_ready",
                "tecrmi_status": "starting",
                "message": "AutoTotal a identificat tipul TecDoc exact; piesele și timpii continuă în paralel.",
            })
            if identification_only:
                save(output, {**base, 'status':'vehicle_ready', 'vehicle':vehicle,
                              'catalog_status':'tecdoc_vehicle_ready', 'identification_only':True,
                              'message':'Vehicul identificat pentru manoperă; căutarea pieselor nu a fost pornită.'})
                return
            base_url = str(identification.get("link") or "").split("#", 1)[0]
            await _evaluate(ws, 10, f"location.href={json.dumps(base_url + '#/standard?ti=' + type_id)}; true")
            await asyncio.sleep(2)
            catalog = await _standard_categories(ws, type_id, 11)
            oil_requirements = await _engine_oil_requirements(ws, type_id, 12, request_id, vin)
            oil_requirements['oe_brand'] = str(vehicle.get('make') or '')
            oil_requirements['oe_only'] = True
            oe_candidates = []
            products = []
            standard_plan = _independent_plan(query)
            oe_targets = _oe_vin_targets(query)
            if oe_targets:
                oe_candidates = await _discover_oe_vin_candidates(ws, identification, vin, query)
                oe_candidates = [candidate for candidate in oe_candidates if _oe_option_allowed(
                    candidate, str(candidate.get("description") or candidate.get("requested_item") or ""), "OE"
                )]
                for index, candidate in enumerate(oe_candidates):
                    try:
                        products.extend(await _search_oe_code_options(
                            ws, candidate, 900 + index * 200
                        ))
                    except Exception as exc:
                        print(f"AUTOTOTAL OE search failed code={candidate.get('oe_code')}: {exc}", flush=True)
            oe_priced_items = {
                _plain(product.get("requested_item")) for product in products
                if product.get("vin_exact_oe_cross_reference")
            }
            for index, item in enumerate(standard_plan):
                # OE-by-VIN cross references are the primary identification
                # path.  Do not mix them with generic category variants for
                # the same requested component.
                if _plain(item.get("requested_item")) in oe_priced_items:
                    continue
                found_products = await _discover_standard_product(
                    ws, item, type_id, catalog, base_url, 30 + index * 10)
                products.extend(found_products)
            # Complete a DSM vehicle with the exact codes fitted previously.
            # This covers items that the standard category tree omits, notably
            # cabin filters, engine oil and the oil-pan drain plug.
            exact_products = []
            exact_candidates = _history_search_candidates(vehicle_hints, query)
            exact_candidates = [candidate for candidate in exact_candidates if _oe_option_allowed(
                candidate, str(candidate.get("description") or candidate.get("requested_item") or ""),
                str(candidate.get("brand") or "OE"),
            )]
            for index, candidate in enumerate(exact_candidates):
                try:
                    found = await _search_code(ws, candidate, 300 + index * 20)
                except Exception:
                    found = None
                if found:
                    exact_products.append(found)
            exact_codes = {
                re.sub(r"[^A-Z0-9]", "", str(p.get("manufacturer_ref") or "").upper())
                for p in exact_products
            }
            products = [p for p in products if re.sub(
                r"[^A-Z0-9]", "", str(p.get("manufacturer_ref") or "").upper()
            ) not in exact_codes] + exact_products
            from original_oil_policy import is_original_engine_oil
            products = [p for p in products if _revision_product_kind(p.get('requested_item') or p.get('description')) != 'engine_oil'
                        or is_original_engine_oil(p, vehicle.get('make'))]
            if ("engine_oil" in _required_product_kinds(query)
                    and not oil_requirements.get('oe_only')
                    and not any(_revision_product_kind(
                        p.get("requested_item") or p.get("description")) == "engine_oil"
                                for p in products)):
                products.extend(await _discover_known_preferred_engine_oil(
                    ws, oil_requirements, 6000))
            if ("engine_oil" in _required_product_kinds(query)
                    and not any(_revision_product_kind(
                        p.get("requested_item") or p.get("description")) == "engine_oil"
                                for p in products)):
                if not oil_requirements.get('engine_oil_options'):
                    oil_requirements.update(_confirmed_oil_requirements(request_id, vin))
                products.extend(await _discover_engine_oil(ws, oil_requirements, 7000))
            from original_oil_policy import is_original_engine_oil
            products = [p for p in products if _revision_product_kind(p.get('requested_item') or p.get('description')) != 'engine_oil'
                        or is_original_engine_oil(p, vehicle.get('make'))]
            products = _keep_one_oil_drain_plug(products)
            required = _required_product_kinds(query)
            found_kinds = {_revision_product_kind(p.get("requested_item") or p.get("description")) for p in products}
            if "accessory_belt_kit" in found_kinds:
                found_kinds.update({"accessory_belt", "accessory_belt_roller", "accessory_belt_tensioner"})
            missing_kinds = sorted(required - found_kinds)
            oe_target_items = {_plain(row.get("requested_item")) for row in oe_targets}
            oe_code_items = {_plain(row.get("requested_item")) for row in oe_candidates}
            oe_priced_items = {
                _plain(row.get("requested_item")) for row in products
                if row.get("vin_exact_oe_cross_reference")
            }
            oe_first_audit = []
            for item in standard_plan:
                name = str(item.get("requested_item") or "")
                normalized = _plain(name)
                if normalized == "kit curea accesorii complet":
                    outcome = "oe_expanded_to_individual_components"
                elif normalized in oe_priced_items:
                    outcome = "oe_priced"
                elif normalized in oe_code_items:
                    outcome = "oe_code_found_tecdoc_fallback"
                elif normalized in oe_target_items:
                    outcome = "oe_not_found_tecdoc_fallback"
                else:
                    outcome = "oe_mapping_missing_tecdoc_fallback"
                oe_first_audit.append({"requested_item": name, "outcome": outcome})
            status = ("ready" if products and not missing_kinds else
                      "partial" if products else
                      ("vehicle_ready" if complete else "vehicle_partial"))
            save(output, {**base, "status": status, "vehicle": vehicle, "products": products,
                          "oe_candidates": oe_candidates,
                          "identification_policy": "OE_VIN_FIRST_THEN_TECDOC_PER_PART",
                          "oe_first_audit": oe_first_audit,
                          "catalog_status": "tecdoc_ready",
                          "tecrmi_status": "ready",
                          "required_product_kinds": sorted(required),
                          "missing_product_kinds": missing_kinds,
                          "haynes_fallback": {"status": "not_started", "message": "Haynes de rezervă se folosește numai manual."},
                          "message": (f"AutoTotal a identificat independent {len(products)} piese și prețuri după VIN."
                                      + (" Lipsesc încă: " + ", ".join(missing_kinds) + "." if missing_kinds else "")
                                      if products else "AutoTotal a identificat vehiculul, dar nu a returnat independent piese cu preț confirmat.")})
    except Exception as exc:
        diagnostic = {**base, "status": "error", "message": str(exc)}
        if "vehicle" in locals():
            diagnostic["vehicle"] = vehicle
        if "vehicle_hints" in locals():
            diagnostic["vehicle_hints"] = vehicle_hints
        save(output, diagnostic)


if __name__ == "__main__":
    from browser_resources import browser_activity_sync
    with browser_activity_sync():
        hints_arg = Path(sys.argv[5]) if len(sys.argv) > 5 else None
        asyncio.run(run(int(sys.argv[1]), sys.argv[2].upper(), sys.argv[3], Path(sys.argv[4]), hints_arg))
