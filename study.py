# /// script
# requires-python = ">=3.12"
# dependencies = ["python-calamine==0.11.0", "numpy==2.4.3"]
# ///
"""SHFE historical feasibility and calendar study. No orders or signals."""

import csv
import hashlib
import io
import json
import re
import shutil
import zipfile
from collections import defaultdict
from datetime import date
from itertools import pairwise
from pathlib import Path
from urllib.request import urlopen

import numpy as np
from python_calamine import CalamineWorkbook

ROOT = Path("dist/shfe")
BASE = "https://www.shfe.com.cn"
HASHES = [
    "79ffb605f4a1b4d786e772f683201a50b3c55b147b1dfd992a2a5e3ccef8b36c",
    "71b8996857b26a5cdb6e84a04ebbf773bffdc2f7b62249fc2573f8ff30a6949b",
    "f2a2f754f700025551db296f5da1c53d0443b36a3b9d66bf8212490771c79d87",
    "feb7cf908c0f748f060fde1c41161cddcc169fba138031871e41a28d26d0d422",
    "e2f25d9e02facde9bbd08dd8a9db8aac45f2729c2200e1995d4ccb99fc795992",
    "a2cc888d9c2abfd2988611c25f6abe860ef167dca46a0ca21e82f273a8f3ec87",
    "e9962695770b84da1001a108fd42b2422ce5be2b9c954fcd7c40e879c32eba48",
    "38be8b5ff728a6aa34aa1e25a961857cac319a194db8f9c161d3e1af10b5399c",
    "605e119b8f6e7cd73b02fa18aa75ce1b388d5628aa024d7f5b7961d028a9ec2c",
    "68505aefe460ffa3167bd200477a5ebb05a8aaac5e477bb013e97ffbcf7bc99e",
    "fe0122e1ff0e072fc200ce924c488407a0305d3e5790692a19efc999709d4902",
]
CODES = ("rb", "hc", "cu", "al", "au", "ag")
MULT = np.array([10, 10, 5, 5, 1000, 15])
TICKS = np.array([1, 1, 10, 5, 0.02, 1])
LOTS = dict(zip(CODES, [30, 30, 5, 5, 3, 2]))


def extract(year, digest):
    archive = ROOT / f"{year}.zip"
    if not archive.exists():
        with urlopen(BASE + "/reports/tradedata/datadownload/download.json", timeout=60) as r:
            files = json.load(r)["data"]["historicalData"]
        url = next(f["url"] for f in files if int(f["year"]) == year and int(f["type"]) == 1)
        tmp = archive.with_suffix(".part")
        with urlopen(BASE + url, timeout=300) as r, tmp.open("wb") as out:
            shutil.copyfileobj(r, out)
        tmp.replace(archive)
    with archive.open("rb") as src:
        assert hashlib.file_digest(src, "sha256").hexdigest() == digest, archive
    cache = ROOT / f"v1-{year}-{digest[:10]}.csv"
    if not cache.exists():
        tmp = cache.with_suffix(".tmp")
        with zipfile.ZipFile(archive) as z, tmp.open("w", newline="") as out:
            writer = csv.writer(out)
            for name in z.namelist():
                if "ine" in name.lower() or not name.endswith((".xls", ".xlsx")):
                    continue
                book = CalamineWorkbook.from_filelike(io.BytesIO(z.read(name)))
                assert len(book.sheet_names) == 1
                rows = book.get_sheet_by_index(0).iter_rows()
                next(rows)
                next(rows)
                header = next(rows)
                if header[0] == "品种":
                    header = header[1:]
                    rows = (r[1:] for r in rows)
                assert [header[i] for i in [0, 2, 4, 7, 11, 13]] == [
                    "合约",
                    "前收盘",
                    "开盘价",
                    "收盘价",
                    "成交量",
                    "持仓量",
                ]
                code = ""
                for row in rows:
                    if row[0]:
                        code = str(row[0]).strip().lower()
                    if code[:2] not in CODES or not re.fullmatch(r"[a-z]{2}\d{4}", code):
                        continue
                    day = str(row[1]).strip()
                    if not re.fullmatch(r"\d{8}", day):
                        continue
                    scale = 2 if year < 2020 else 1
                    writer.writerow(
                        [
                            day,
                            code,
                            row[2] or 0,
                            row[4] or 0,
                            row[7] or 0,
                            float(row[11] or 0) / scale,
                            float(row[13] or 0) / scale,
                        ]
                    )
        tmp.replace(cache)
    return cache


def panel():
    ROOT.mkdir(exist_ok=True, parents=True)
    data = defaultdict(dict)
    for year, digest in enumerate(HASHES, 2015):
        with extract(year, digest).open() as f:
            for day, code, *row in csv.reader(f):
                d = date.fromisoformat(day)
                assert d.year == year and code not in data[d], (d, code)
                data[d][code] = tuple(map(float, row))
        print(year, sum(d.year == year for d in data), len(data), flush=True)
    dates = sorted(data)
    print("rows", sum(map(len, data.values())))
    return dates, data


def official(path):
    cache = ROOT / Path(path).name
    if not cache.exists():
        with urlopen(BASE + "/data/" + path + ".dat", timeout=60) as r:
            raw = r.read()
        json.loads(raw)
        cache.write_bytes(raw)
    return json.loads(cache.read_bytes())


def delivery(dates, data):
    limits = LOTS
    events = {}
    for year in range(2022, 2027):
        for row in official(f"calendar/calendar_{year}"):
            for key in ("tradeExit", "tradeAdjust", "tradeLastDate"):
                for k in re.findall(r"(?:CU|AU|AL|RB|HC|AG)\d{4}", row[key] or ""):
                    code = k.lower()
                    if key == "tradeAdjust":
                        n = re.search(k + r".*?(\d+)手", row[key], re.DOTALL)
                        assert n and int(n[1]) == limits[code[:2]], (k, row[key])
                    assert (code, key) not in events
                    events[code, key] = date.fromisoformat(row["tradeDate"])
    with (ROOT / "delivery.csv").open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            [
                "contract",
                "adjust",
                "exit",
                "last",
                "sessions",
                "nearStress",
                "eitherStress",
                "priorVolume",
                "minMarkVolume",
                "nearMinusNextCNY",
            ]
        )
        for j, p in enumerate(CODES):
            records = []
            for month in range(1, 48):  # Feb 2022 - Dec 2025
                k = p + f"{22 + month // 12}{month % 12 + 1:02}"
                nxt = p + f"{22 + (month + 1) // 12}{(month + 1) % 12 + 1:02}"
                a, b, last = [
                    events[k, key] for key in ("tradeAdjust", "tradeExit", "tradeLastDate")
                ]
                i, e, l = map(dates.index, [a, b, last])
                assert i <= e < l and k[2:] == last.strftime("%y%m")
                assert l - e == (3 if k[2:] < "2311" else 5)
                prior = data[dates[i - 1]]
                scale = MULT[j] * limits[p]
                stress = prior[k][2] * scale * 0.05
                prior_volume = min(prior[x][3] for x in (k, nxt))
                t = dates[max(i, e - 1)]
                v = min(data[d][x][3] for d in (a, t) for x in (k, nxt))
                diff = scale * sum(
                    sign * (data[t][x][2] - data[a][x][2]) for sign, x in [(1, k), (-1, nxt)]
                )
                records.append(
                    (
                        e - i,
                        l - e,
                        stress,
                        prior_volume,
                        v,
                        diff,
                        max(prior[k][2], prior[nxt][2]) * scale * 0.05,
                    )
                )
                out.writerow([k, a, b, last, e - i, stress, records[-1][-1], prior_volume, v, diff])
            days, lead, risk, volume, mark, drift, both = np.array(records).T
            if j == 0:
                for period in [slice(0, 21), slice(21, None)]:
                    print(
                        "calendar",
                        np.unique(lead[period], return_counts=True),
                        np.unique(days[period], return_counts=True),
                    )
            print(
                p,
                "sessions",
                int(days.sum()),
                "risk range",
                risk.min(),
                risk.max(),
                "days lost",
                int(lead.sum()),
            )
            for budget in (15000, 30000, 60000, 150000):
                room = (days >= 2) & (both <= budget)
                active = room & (volume >= 1000)
                ok = active & (mark > 0)
                delta = drift[ok]
                if budget == 30000 and len(delta):
                    tick = limits[p] * MULT[j] * TICKS[j]
                    print(
                        "Min group tick",
                        tick,
                        "oracle over next long/short",
                        [np.maximum(0, delta * s).sum() for s in (1, -1)],
                    )
                    print(
                        "oracle vs next long by incremental ticks",
                        [np.maximum(0, delta - cost * tick).sum() for cost in (0, 1, 2, 4)],
                    )
                    for subset in [slice(0, 21), slice(21, None)]:
                        sub = drift[subset][ok[subset]]
                        print(
                            "by rule: N, positive, negative",
                            len(sub),
                            sub[sub > 0].sum(),
                            sub[sub < 0].sum(),
                        )
                    print(
                        "volume >=5000",
                        (ok & (volume >= 5000)).sum(),
                        "prior thin excluded",
                        sum(volume < 1000),
                    )
                print(
                    budget,
                    room.sum(),
                    active.sum(),
                    ok.sum(),
                    "1% mark volume",
                    (ok & (mark >= 100 * limits[p])).sum(),
                    "exact half",
                    (ok & (2 * both <= budget)).sum(),
                    "abs sum/max, signed sum",
                    round(abs(delta).sum()),
                    round(abs(delta).max(initial=0)),
                    round(delta.sum()),
                )
    for k in ("cu2510", "cu2610"):
        print(k, [str(events[k, x]) for x in ("tradeAdjust", "tradeExit", "tradeLastDate")])
    return events


def instructions(events):
    folder = "busiparamdata/future/"
    daily = "tradedata/future/dailydata/"
    for end, restart in [
        ("20260831", "20260901"),
        ("20260930", "20261008"),
        ("20261030", "20261102"),
        ("20261130", "20261201"),
    ]:

        def listing(d):
            rows = official(folder + "SpreadOrder" + d)["SpreadOrder"]
            assert all(x["busiDate"] == d for x in rows)
            return {
                x["spreadInstrumentID"]: x
                for x in rows
                if x["legInstrumentID1"][:2] in CODES
                and x["legInstrumentID1"][:2] == x["legInstrumentID2"][:2]
                and x["allowPersonOpen"] == "1"
            }

        old, new = listing(end), listing(restart)
        expired = {k for k, x in old.items() if x["expireDate"] == end}
        gone = old.keys() - new.keys()
        assert expired == gone
        print(end, "listed expired", len(old), len(gone))
        settlement = {
            r["PRODUCTGROUPID"] + str(r["DELIVERYMONTH"]): r["PRESETTLEMENTPRICE"]
            for r in official(daily + "kx" + end)["o_curinstrument"]
        }
        stress = []
        for key in gone:
            x = old[key]
            p = x["legInstrumentID1"][:2]
            stress.append(
                0.05
                * LOTS[p]
                * MULT[CODES.index(p)]
                * max(settlement[x["legInstrumentID1"]], settlement[x["legInstrumentID2"]])
            )
        print(
            "stress counts 30/60/150k",
            [int(sum(v <= b for v in stress)) for b in (30000, 60000, 150000)],
            "minimum",
            min(stress),
        )
        legs = sorted({old[k]["legInstrumentID1"] for k in gone})
        for k in legs:
            assert events[k, "tradeAdjust"] == date.fromisoformat(end)
            print(k, events[k, "tradeExit"])
    args = {
        r["INSTRUMENTID"]: r
        for r in official(folder + "ContractDailyTradeArgument20261008")[
            "ContractDailyTradeArgument"
        ]
    }
    for d in ("20251009", "20261008"):
        rows = official(daily + "kx" + d)["o_curinstrument"]
        for row in rows:
            p = row["PRODUCTGROUPID"]
            if p not in ("cu", "al", "rb", "au") or row["DELIVERYMONTH"] != d[2:4] + "10":
                continue
            print(d, p, row["VOLUME"])
            if d == "20261008":
                a = args[p + "2610"]
                block = LOTS[p]
                nominal = row["PRESETTLEMENTPRICE"] * block * MULT[CODES.index(p)]
                print(
                    "settle margin limit shock",
                    row["PRESETTLEMENTPRICE"],
                    a["SPEC_LONGMARGINRATIO"],
                    a["UPPER_VALUE"],
                    nominal * float(a["UPPER_VALUE"]),
                )


def windows(dates, data, horizon=10):
    returns, gaps, starts, volumes, fees, notional = [], [], [], [], [], []
    for i in range(1, len(dates) - horizon):
        d = dates[i]
        old = data[dates[i - 1]]
        window = dates[i : i + horizon + 1]

        def eligible(k, d=d, old=old):
            months = 12 * (2000 + int(k[2:4]) - d.year) + int(k[-2:]) - d.month
            return months >= (3 if horizon == 20 else 2) and old[k][3] >= 1000

        chosen = [
            max(
                (k for k in old if k.startswith(p) and eligible(k)),
                key=lambda k: (old[k][4], k),
                default=None,
            )
            for p in CODES
        ]
        if None in chosen:
            print("No candidate", d, chosen)
            continue
        bars = np.array([[data[t][k] for k in chosen] for t in window])
        assert np.allclose(bars[1:, :, 0], bars[:-1, :, 2]), (d, chosen)
        assert (bars[:, :, 2] > 0).all()
        prev = np.array([old[k][2] for k in chosen])
        volumes.append(bars[:, :, 3].min(axis=0))
        fees.append(TICKS / prev)
        notional.append(bars[0, :, 2] * MULT)
        returns.append(np.diff(bars[:, :, 2], axis=0) / bars[0, :, 2])
        gaps.append([(t - s).days for s, t in pairwise(window)])
        starts.append(d)
    return tuple(map(np.array, (starts, returns, gaps, volumes, fees, notional)))


def tail(ret):
    # Mean of largest 5% of absolute terminal moves, per series, then equal weight.
    k = int(np.ceil(len(ret) * 0.05))
    return np.sort(np.abs(ret), axis=0)[-k:].mean()


def drawdowns(ret, mask):
    # High-water decline on marked wealth. Reset each window and evaluate both signs.
    path = np.pad((ret * mask[:, :, None]).cumsum(axis=1), ((0, 0), (1, 0), (0, 0)))
    path = np.concatenate([path, -path], axis=2)
    for size in (0.25, 0.5, 1):
        wealth = 1 + size * path
        peak = np.maximum.accumulate(wealth, axis=1)
        dd = (1 - wealth / peak).max(axis=1)
        print(
            "DD",
            size,
            "count >=5%, n, max%",
            (dd >= 0.05 - 1e-12).sum(),
            dd.size,
            round(dd.max() * 100, 3),
        )


def policy(ret, gaps, details=False):
    crossing = gaps >= 4
    masks = {
        "reject": np.broadcast_to(~crossing.any(axis=1, keepdims=True), gaps.shape),
        "stop": ~np.maximum.accumulate(crossing, axis=1),
        "skip": ~crossing,
    }
    base = ret.sum(axis=1)
    result = []
    for name, mask in masks.items():
        f = mask.mean()
        realized = (ret * mask[:, :, None]).sum(axis=1)
        rms = np.sqrt(np.mean(realized**2))
        ratio = rms / (f * np.sqrt(np.mean(base**2)))
        extreme = tail(realized) / (f * tail(base))
        result.extend([ratio, extreme])
        if details:
            cal = (gaps * mask).sum() / gaps.sum()
            print("calendar-day exposure, RMS ratio", cal, ratio * f / cal)
            print(
                name,
                "exposure RMSbp scaledRMSbp tailbp scaledTailbp ratios",
                np.round(
                    [
                        f,
                        rms * 1e4,
                        rms * 1e4 / ratio,
                        tail(realized) * 1e4,
                        tail(base) * f * 1e4,
                        ratio,
                        extreme,
                    ],
                    5,
                ),
            )
            print(
                "individual RMS ratios",
                np.round(np.sqrt((realized**2).sum(axis=0) / (base**2).sum(axis=0)) / f, 3),
            )
            if ret.shape[-1] == 6:
                drawdowns(ret, mask)
                print("Scaled")
                drawdowns(ret, np.full(gaps.shape, f))
    return np.array(result)


def checks(ret, gaps, years):
    cross = gaps >= 4
    x = ret.sum(axis=1)
    skip = (ret * (~cross)[:, :, None]).sum(axis=1)
    flagged = cross.any(axis=1)
    p = flagged.mean()
    removed = (x[flagged] ** 2).sum() / (x**2).sum()
    print("reject fraction, second moment removed, hurdle", p, removed, 2 * p - p * p)
    print("RMS ratios vs randomized adjacent lot counts")
    for n in (1, 2, 5, 10):
        u = ((1 - p) * n) % 1
        print(n, np.sqrt((1 - removed) / ((1 - p) ** 2 + u * (1 - u) / n**2)))
    # Paired resampling of start years. Keep all products and windows together.
    totals = np.array(
        [
            [
                len(x[t]),
                cross[t].sum() / cross.shape[1],
                (x[t] ** 2).sum(),
                (skip[t] ** 2).sum(),
                flagged[t].sum(),
                (x[t & ~flagged] ** 2).sum(),
            ]
            for y in np.unique(years)
            if (t := years == y).any()
        ]
    )
    rng = np.random.default_rng(20261224)
    sample = rng.integers(len(totals), size=(10000, len(totals)))
    n, off, sq, ssq, omit, rsq = totals[sample].sum(axis=1).T
    for ratio in (
        np.sqrt(ssq / sq) / (1 - off / n),
        np.sqrt(rsq / sq) / (1 - omit / n),
        np.sqrt(rsq / sq / (1 - omit / n)),
    ):
        print("year resampling 2.5/50/97.5", np.quantile(ratio, [0.025, 0.5, 0.975]))


def closures(starts, r, gaps, volumes, fees, notional):
    years = np.array([d.year for d in starts])
    cross = gaps >= 4
    print(
        "sample",
        len(r),
        starts[0],
        starts[-1],
        "min volume",
        volumes.min(axis=0),
        "crossing windows",
        cross.any(axis=1).sum(),
        "multiple",
        (cross.sum(axis=1) > 1).sum(),
    )
    assert not (cross[:, 1:] & cross[:, :-1]).any()
    print(
        "skip extra paired turns",
        cross[:, 1:-1].sum(),
        "one tick bp",
        np.median(fees * 1e4, axis=0),
    )
    exposures = np.nonzero(cross)
    print(
        "unique gaps",
        len(set(exposures[0] + exposures[1])),
        "skipped steps",
        cross.sum(),
        "step squared share",
        (r[cross] ** 2).sum() / (r**2).sum(),
    )
    checks(r, gaps, years)
    for t in [
        np.ones(len(r), bool),
        years <= 2019,
        years >= 2020,
        (years != 2020) & (years != 2025),
        volumes.min(axis=1) >= 1000,
    ]:
        print("window group", t.sum(), np.round(policy(r[t], gaps[t], t.all()), 4))
    annual = np.array([policy(r[years == y], gaps[years == y]) for y in np.unique(years)])
    print("years lower", (annual < 1).sum(axis=0), "range", annual.min(0), annual.max(0))
    print("yearly ratios", np.round(annual, 3))
    spread = (r[:, :, ::2] - r[:, :, 1::2]) / 2
    print("spreads", policy(spread, gaps, True))
    checks(spread, gaps, years)
    cash = r * notional[:, None, :]
    cash_sq = (cash.sum(axis=1) ** 2).sum(axis=0)
    print("CNY by lot, squared shares", cash_sq / cash_sq.sum())
    checks(cash, gaps, years)


if __name__ == "__main__":
    dates, data = panel()
    instructions(delivery(dates, data))
    closures(*windows(dates, data))
    for h in (5, 20):
        _, r, gaps, *_ = windows(dates, data, h)
        print("horizon", h, len(r), policy(r, gaps))
