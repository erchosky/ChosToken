// Frases rotativas de curiosidades de tokens, cronotipo y temporizador de animación del perfil.
import {
  t,
  integerFormat,
  decimalFormat,
  formatTime,
  formatHourLabel,
} from "./i18n.js";
import { state, byId, compact, dateKey } from "./state.js";
import {
  PF_BOOKS_SPEC,
  PF_HEIGHTS_SPEC,
  PF_DISTANCES_SPEC,
  PF_WORDS_PER_TOKEN,
  PF_TOKENS_PER_PAGE,
  PF_ROTATE_MS,
  PF_CHRONO_SPEC,
  pfDate,
  pfDiff,
  pfLongDay,
  pfPct,
  pfDuration,
} from "./profile-constants.js";
import { pfCacheRate } from "./profile-data.js";

let pfTick = 0;
function pfSeed(a) {
  const day = pfDiff("2024-01-01", dateKey(new Date()));
  if (!a) return day;
  const sig = Math.round(a.sum[0] / 997) + Math.round(a.sum[7] / 313) * 3 + Math.round(a.sum[8] / 211) * 7 +
    (a.peak ?? 0) * 17 + (a.active || 0) * 31 + (a.sessions || 0) * 13;
  return Math.abs((day * 37 + sig) | 0);
}
function pfPick(list, seedOrOffset = 0, offset = 0) {
  if (!list.length) return "";
  const base = typeof seedOrOffset === "object" ? pfSeed(seedOrOffset) : pfSeed(null) + seedOrOffset;
  return list[(base + pfTick + offset) % list.length];
}
const pfTimes = x => (x >= 10 ? integerFormat : decimalFormat).format(x);
const pfPlural = (n, one, many) => `${pfTimes(n)} ${n >= 1 && n < 1.5 ? one : many}`;
function pfSpan(sec) {
  const h = sec / 3600, d = h / 24;
  if (h < 1) return `${integerFormat.format(Math.max(1, sec / 60))} min`;
  if (h < 48) return `${decimalFormat.format(h)} h`;
  if (d < 60) return `${integerFormat.format(d)} ${t("common.dayMany")}`;
  if (d < 730) return `${integerFormat.format(d / 30.44)} ${t("common.monthMany")}`;
  return `${decimalFormat.format(d / 365.25)} ${t("common.yearMany")}`;
}
function pfMeters(m) {
  if (m < 1) return `${integerFormat.format(Math.max(1, m * 100))} cm`;
  if (m < 1000) return `${decimalFormat.format(m)} m`;
  return `${(m >= 1e5 ? integerFormat : decimalFormat).format(m / 1000)} km`;
}
function pfFits(list, value, min = 2, max = 5000) {
  return list.filter(([, unit]) => value / unit >= min && value / unit <= max).reverse();
}
function pfSpread(list, n) {
  if (list.length <= n) return list;
  return Array.from({ length: n }, (_, i) => list[Math.round(i * (list.length - 1) / (n - 1))]);
}

export function pfFunLines(a, { trollOnly = false, mix: mixMode = state.pfState.mix } = {}) {
  const total = a.sum[0], inp = a.sum[7], out = a.sum[8], read = a.sum[9], write = a.sum[10], raw = a.sum[11];
  const nocache = mixMode === "nocache";
  const shown = Math.max(0, total - (nocache ? read : 0));
  const io = inp + out, cat = {};
  const add = (kind, text, troll = false) => { (cat[kind] = cat[kind] || []).push({ text, troll }); };
  if (!(io > 0) && !(total > 0)) return [];
  const books = PF_BOOKS_SPEC.map(([key, amount]) => [t(key), amount]);
  const heights = PF_HEIGHTS_SPEC.map(([key, amount]) => [t(key), amount]);
  const distances = PF_DISTANCES_SPEC.map(([key, amount]) => [t(key), amount]);

  const cacheRate = pfCacheRate(a);
  if (nocache) {
    const barTotal = inp + out + write;
    const inpPct = barTotal > 0 ? 100 * inp / barTotal : 0;
    const outPct = barTotal > 0 ? 100 * out / barTotal : 0;
    const wrPct = barTotal > 0 ? 100 * write / barTotal : 0;
    if (read > 0 && shown > 0) {
      add("desglose", t("pf.fun.nc.hide1", { read: compact(read), shown: compact(shown) }), true);
      add("desglose", t("pf.fun.nc.hide2", { read: compact(read), shown: compact(shown) }), true);
      add("desglose", t("pf.fun.nc.hide3", { total: compact(total), shown: compact(shown) }), true);
      const wrTail = write > 0 ? t("pf.fun.nc.wrTail", { wrPct: pfPct(wrPct, 1) }) : "";
      add("desglose", t("pf.fun.nc.hide4", { shown: compact(shown), inpPct: pfPct(inpPct, 1), outPct: pfPct(outPct, 1), wrTail }), false);
      add("desglose", t("pf.fun.nc.hide5", { shown: compact(shown), inpPct: pfPct(inpPct, 1) }), false);
    } else if (shown > 0) {
      add("desglose", t("pf.fun.nc.noRead1", { shown: compact(shown) }), true);
      add("desglose", t("pf.fun.nc.noRead2", { shown: compact(shown) }), true);
    }
    if (write > 0 && barTotal > 0) {
      if (wrPct >= 30) {
        add("desglose", t("pf.fun.nc.wrHigh1", { wrPct: pfPct(wrPct, 1), write: compact(write) }), true);
        add("desglose", t("pf.fun.nc.wrHigh2", { wrPct: pfPct(wrPct, 1), write: compact(write) }), true);
      } else if (wrPct >= 10) {
        add("desglose", t("pf.fun.nc.wrMid", { wrPct: pfPct(wrPct, 1), write: compact(write) }), false);
      }
    }
    if (inp > 0 && out > 0) {
      if (inp / out >= 8) {
        const ratio = pfTimes(inp / out);
        add("ratio", t("pf.fun.nc.inHuge1", { inp: compact(inp), out: compact(out), ratio }), true);
        add("ratio", t("pf.fun.nc.inHuge2", { inpPct: pfPct(inpPct, 1), outPct: pfPct(outPct, 1) }), true);
        add("ratio", t("pf.fun.nc.inHuge3", { ratio }), true);
      } else if (inp / out >= 2.5) {
        const ratio = pfTimes(inp / out);
        add("ratio", t("pf.fun.nc.inHigh1", { inp: compact(inp), inpPct: pfPct(inpPct, 1), out: compact(out), outPct: pfPct(outPct, 1) }), true);
        add("ratio", t("pf.fun.nc.inHigh2", { ratio }), true);
        add("ratio", t("pf.fun.nc.inHigh3", { out: compact(out), inp: compact(inp), ratio }), false);
      } else if (out / inp >= 2.5) {
        const ratio = pfTimes(out / inp);
        add("ratio", t("pf.fun.nc.outHigh1", { out: compact(out), outPct: pfPct(outPct, 1), inp: compact(inp) }), true);
        add("ratio", t("pf.fun.nc.outHigh2", { ratio }), true);
        add("ratio", t("pf.fun.nc.outHigh3", { ratio, out: compact(out), inp: compact(inp) }), true);
      } else if (out / inp >= 1.4) {
        const ratio = pfTimes(out / inp);
        add("ratio", t("pf.fun.nc.outMid1", { ratio, out: compact(out), inp: compact(inp) }), true);
        add("ratio", t("pf.fun.nc.outMid2", { ratio, out: compact(out), inp: compact(inp) }), false);
      } else {
        add("ratio", t("pf.fun.nc.even1", { inpPct: pfPct(inpPct, 1), outPct: pfPct(outPct, 1) }), true);
        add("ratio", t("pf.fun.nc.even2", { inp: compact(inp), out: compact(out) }), false);
      }
    }
    if (write > read && write > 5e4) add("ratio", t("pf.fun.nc.wrTragedy", { write: compact(write) }), true);
    if (raw > 0 && shown > 0 && raw / shown >= .4) {
      add("ratio", t("pf.fun.nc.rawHigh", { rawPct: pfPct(100 * raw / shown), raw: compact(raw) }), true);
    }
    const v = shown > 0 ? shown : total;
    const vc = compact(v);
    if (v < 1e5) {
      add("volumen", t("pf.fun.nc.vol1a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol1b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol1c", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol1d", { v: vc }), false);
    } else if (v < 2e6) {
      add("volumen", t("pf.fun.nc.vol2a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol2b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol2c", { v: vc }), true);
    } else if (v < 2e7) {
      add("volumen", t("pf.fun.nc.vol3a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol3b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol3c", { v: vc }), true);
    } else if (v < 1e8) {
      add("volumen", t("pf.fun.nc.vol4a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol4b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol4c", { v: vc }), true);
    } else if (v < 5e8) {
      add("volumen", t("pf.fun.nc.vol5a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol5b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol5c", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol5d", { v: vc }), true);
    } else {
      add("volumen", t("pf.fun.nc.vol6a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol6b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol6c", { v: vc }), true);
    }
    if (io > 0) {
      const fits = pfFits(books, io);
      if (!fits.length) fits.push([...books].reverse().find(([, amount]) => io >= amount) || books[0]);
      const forms = [
        [(x, name) => t("pf.fun.nc.book1", { io: compact(io), x, name }), true],
        [(x, name) => t("pf.fun.nc.book2", { io: compact(io), x, name }), true],
        [(x, name) => t("pf.fun.nc.book3", { io: compact(io), x, name }), false],
      ];
      pfSpread(fits, 3).forEach(([name, amount], i) => {
        const [fn, troll] = forms[i % forms.length];
        add("obras", fn(pfTimes(io / amount), name), troll);
      });
    }
    if (out > 0) {
      const words = out * PF_WORDS_PER_TOKEN;
      const work = words / 40 / 60 / 8;
      const workText = work >= 440
        ? `${decimalFormat.format(work / 220)} ${t("common.workingYears")}`
        : pfPlural(Math.max(1, work), t("common.workdayOne"), t("common.workdayMany"));
      add("tiempo", t("pf.fun.nc.type", { out: compact(out), work: workText }), true);
      add("tiempo", t("pf.fun.nc.read", { out: compact(out), span: pfSpan(words / 250 * 60) }), true);
    }
    if (io > 0) {
      const pages = io / PF_TOKENS_PER_PAGE, pile = pages * .05 / 1000;
      const tall = [...heights].reverse().find(([, h]) => pile >= h);
      const tail = tall
        ? (pile / tall[1] >= 2 ? t("pf.fun.nc.pileMulti", { times: pfTimes(pile / tall[1]), name: tall[0] }) : t("pf.fun.nc.pileTaller", { name: tall[0] }))
        : "";
      const end = pile >= 50 ? t("pf.fun.nc.pileTroll") : ".";
      add("papel", t("pf.fun.nc.pile", { io: compact(io), pages: integerFormat.format(Math.max(1, pages)), height: pfMeters(pile), tail, end }), pile >= 50);
    }
  } else {
    if (cacheRate !== null) {
      const pct = pfPct(cacheRate, 1);
      const rc = compact(read);
      if (cacheRate >= 95) {
        add("desglose", t("pf.fun.c.cr95a", { pct, read: rc }), true);
        add("desglose", t("pf.fun.c.cr95b", { pct }), true);
        add("desglose", t("pf.fun.c.cr95c", { pct }), true);
        add("desglose", t("pf.fun.c.cr95d", { pct, read: rc }), true);
        add("desglose", t("pf.fun.c.cr95e", { pct }), true);
        add("desglose", t("pf.fun.c.cr95f", { pct, read: rc }), false);
      } else if (cacheRate >= 85) {
        add("desglose", t("pf.fun.c.cr85a", { pct }), true);
        add("desglose", t("pf.fun.c.cr85b", { pct, read: rc }), true);
        add("desglose", t("pf.fun.c.cr85c", { pct }), true);
        add("desglose", t("pf.fun.c.cr85d", { pct, read: rc }), false);
      } else if (cacheRate >= 60) {
        add("desglose", t("pf.fun.c.cr60a", { pct }), true);
        add("desglose", t("pf.fun.c.cr60b", { pct }), true);
        add("desglose", t("pf.fun.c.cr60c", { pct, read: rc }), false);
      } else if (cacheRate >= 20) {
        add("desglose", t("pf.fun.c.cr20a", { pct }), true);
        add("desglose", t("pf.fun.c.cr20b", { pct }), true);
        add("desglose", t("pf.fun.c.cr20c", { pct }), true);
        add("desglose", t("pf.fun.c.cr20d", { pct, read: rc }), false);
      } else if (cacheRate > 0) {
        add("desglose", t("pf.fun.c.crLow1", { pct }), true);
        add("desglose", t("pf.fun.c.crLow2", { pct }), true);
        add("desglose", t("pf.fun.c.crLow3", { pct }), true);
      } else if (inp > 0) {
        add("desglose", t("pf.fun.c.crZero1"), true);
        add("desglose", t("pf.fun.c.crZero2"), true);
        add("desglose", t("pf.fun.c.crZero3", { inp: compact(inp) }), false);
      }
    }
    if (read > 0 && io > 0 && read / io >= 10) {
      add("ratio", t("pf.fun.c.reread1", { io: compact(io), ratio: pfTimes(read / io), read: compact(read) }), true);
      add("ratio", t("pf.fun.c.reread2", { pct: pfPct(100 * read / total, 1), inp: compact(inp), out: compact(out) }), true);
    } else if (inp > 0 && out > 0) {
      if (inp / out >= 4) {
        const ratio = pfTimes(inp / out);
        add("ratio", t("pf.fun.c.in4a", { ratio, inp: compact(inp), out: compact(out) }), true);
        add("ratio", t("pf.fun.c.in4b", { ratio }), true);
      } else if (out / inp >= 2) {
        add("ratio", t("pf.fun.c.out2", { ratio: pfTimes(out / inp), out: compact(out), inp: compact(inp) }), true);
      } else {
        add("ratio", t("pf.fun.c.even", { inp: compact(inp), out: compact(out), total: compact(total) }), false);
      }
    }
    if (write > 0 && read / write >= 50) {
      const ratio = pfTimes(read / write);
      add("ratio", t("pf.fun.c.wr50a", { write: compact(write), ratio }), true);
      add("ratio", t("pf.fun.c.wr50b", { write: compact(write), ratio, read: compact(read) }), true);
      add("ratio", t("pf.fun.c.wr50c", { ratio, read: compact(read) }), false);
    } else if (write > 0 && read / write >= 15) {
      add("ratio", t("pf.fun.c.wr15", { ratio: pfTimes(read / write) }), true);
    } else if (write > read && write > 5e4) {
      add("ratio", t("pf.fun.c.wrMore1", { write: compact(write), read: compact(read) }), true);
      add("ratio", t("pf.fun.c.wrMore2", { write: compact(write), read: compact(read) }), true);
    }
    if (raw > 0 && raw / total >= .4) {
      const pct = pfPct(100 * raw / total);
      add("ratio", t("pf.fun.c.raw1", { pct, total: compact(total) }), true);
      add("ratio", t("pf.fun.c.raw2", { pct, raw: compact(raw) }), true);
    }
    const tc = compact(total);
    if (total < 1e5) {
      add("volumen", t("pf.fun.c.vol1a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol1b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol1c", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol1d", { total: tc }), false);
    } else if (total < 2e6) {
      add("volumen", t("pf.fun.c.vol2a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol2b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol2c", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol2d", { total: tc }), false);
    } else if (total < 5e7) {
      add("volumen", t("pf.fun.c.vol3a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol3b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol3c", { total: tc }), true);
    } else if (total < 5e8) {
      add("volumen", t("pf.fun.c.vol4a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol4b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol4c", { total: tc }), true);
    } else if (total < 2.5e9) {
      add("volumen", t("pf.fun.c.vol5a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol5b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol5c", { total: tc }), true);
    } else {
      add("volumen", t("pf.fun.c.vol6a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6c", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6d", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6e", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6f", { total: tc }), true);
    }
    if (io > 0) {
      const fits = pfFits(books, io);
      if (!fits.length) fits.push([...books].reverse().find(([, amount]) => io >= amount) || books[0]);
      const forms = [
        [(x, name) => t("pf.fun.c.book1", { io: compact(io), x, name }), true],
        [(x, name) => t("pf.fun.c.book2", { x, name }), false],
        [(x, name) => t("pf.fun.c.book3", { io: compact(io), x, name }), true],
        [(x, name) => t("pf.fun.c.book4", { io: compact(io), x, name }), false],
      ];
      pfSpread(fits, 4).forEach(([name, amount], i) => {
        const [fn, troll] = forms[i % forms.length];
        add("obras", fn(pfTimes(io / amount), name), troll);
      });
    }
    if (out > 0) {
      const words = out * PF_WORDS_PER_TOKEN;
      add("tiempo", t("pf.fun.c.audio", { out: compact(out), span: pfSpan(words / 150 * 60) }), false);
      const work = words / 40 / 60 / 8;
      const workText = work >= 440
        ? `${decimalFormat.format(work / 220)} ${t("common.workingYears")}`
        : pfPlural(Math.max(1, work), t("common.workdayOne"), t("common.workdayMany"));
      add("tiempo", t("pf.fun.c.type", { out: compact(out), work: workText }), true);
      if (a.agentSeconds > 600) {
        const wpm = words / (a.agentSeconds / 60);
        if (wpm >= 40) add("tiempo", t("pf.fun.c.wpm", { wpm: integerFormat.format(wpm), times: pfTimes(wpm / 40) }), true);
      }
    }
    if (io > 0) {
      const line = io * 4 * .0025;
      const far = [...distances].reverse().find(([, d]) => line >= d);
      const tail = far
        ? (line / far[1] >= 2 ? t("pf.fun.c.lineMulti", { times: pfTimes(line / far[1]), name: far[0] }) : t("pf.fun.c.lineFar", { name: far[0] }))
        : ".";
      add("papel", t("pf.fun.c.line", { io: compact(io), dist: pfMeters(line), tail }), false);
    }
  }

  const order = ["desglose", "volumen", "ratio", "obras", "tiempo", "papel"];
  const lines = [];
  for (let i = 0; order.some(k => cat[k] && cat[k][i]); i++) {
    for (const k of order) {
      const item = cat[k] && cat[k][i];
      if (item && (!trollOnly || item.troll)) lines.push(item.text);
    }
  }
  return lines.length || !trollOnly ? lines : pfFunLines(a, { trollOnly: false, mix: mixMode });
}

export function pfFunLine(a, opts = {}) {
  const mixMode = opts.mix || state.pfState.mix;
  return pfPick(pfFunLines(a, { ...opts, mix: mixMode }), a, mixMode === "nocache" ? 1 : 0);
}

const pfClockTime = epoch => formatTime(new Date(epoch * 1000));

function pfHourFacts(a) {
  const ht = a.hourTokens, total = ht.reduce((x, y) => x + y, 0);
  if (!(total > 0)) return [];
  const share = (from, to) => 100 * ht.slice(from, to).reduce((x, y) => x + y, 0) / total;
  const facts = [];
  const peak = formatHourLabel(a.peak);
  const night = Math.round(share(0, 6));
  if (night >= 35) {
    facts.push(t("pf.hour.n35a", { night }), t("pf.hour.n35b", { night }), t("pf.hour.n35c", { night }), t("pf.hour.n35d", { night }));
  } else if (night >= 15) {
    facts.push(t("pf.hour.n15a", { night }), t("pf.hour.n15b", { night }), t("pf.hour.n15c", { night }), t("pf.hour.n15d", { night }));
  } else if (night >= 5) {
    facts.push(t("pf.hour.n5a", { night }), t("pf.hour.n5b", { night }));
  } else if (night > 0) {
    facts.push(t("pf.hour.n1", { night }));
  } else {
    facts.push(t("pf.hour.n0a"), t("pf.hour.n0b"));
  }
  const blocks = [
    [t("pf.block.night"), 0, 6],
    [t("pf.block.morning"), 6, 12],
    [t("pf.block.afternoon"), 12, 18],
    [t("pf.block.evening"), 18, 24],
  ];
  const block = blocks.map(([name, from, to]) => [name, from, to, share(from, to)]).sort((x, y) => y[3] - x[3])[0];
  facts.push(t("pf.hour.block", { block: block[0], from: formatHourLabel(block[1]), to: formatHourLabel(block[2]), pct: pfPct(block[3]) }));
  if (block[3] >= 55) facts.push(t("pf.hour.blockDom", { pct: pfPct(block[3]), block: block[0] }));
  const sorted = [...ht].sort((x, y) => y - x);
  let half = 0, acc = 0;
  while (acc < total / 2) acc += sorted[half++];
  if (half <= 2) facts.push(t("pf.hour.half2", { half, unit: half === 1 ? t("common.hourOne") : t("common.hourMany") }));
  else if (half <= 4) facts.push(t("pf.hour.half4", { half }));
  else if (half >= 9) facts.push(t("pf.hour.half9", { half }));
  else if (half >= 8) facts.push(t("pf.hour.half8", { half }));
  const top = Math.round(100 * sorted[0] / total);
  if (top >= 25) facts.push(t("pf.hour.top25", { peak, top }));
  else if (top >= 12) facts.push(t("pf.hour.top12", { peak, top }));
  else facts.push(t("pf.hour.topLow", { peak, top }));

  if (a.sum[0] >= 5e8 && (a.peak < 6 || a.peak >= 22)) {
    facts.push(t("pf.hour.heavyNight1", { tokens: compact(a.sum[0]), peak }));
    facts.push(t("pf.hour.heavyNight2", { tokens: compact(a.sum[0]), peak }));
  } else if (a.sum[0] < 1e6 && (a.peak < 6 || a.peak >= 22)) {
    facts.push(t("pf.hour.lightNight", { tokens: compact(a.sum[0]), peak }));
  } else if (a.sum[0] >= 5e8 && a.peak >= 9 && a.peak < 18) {
    facts.push(t("pf.hour.heavyDay", { tokens: compact(a.sum[0]), peak }));
  }

  let gap = null;
  for (let h = 0; h < 24; h++) {
    if (ht[h] || !ht[(h + 23) % 24]) continue;
    let n = 0;
    while (n < 24 && !ht[(h + n) % 24]) n++;
    if (!gap || n > gap.n) gap = { h, n };
  }
  if (gap && gap.n >= 9) {
    const to = formatHourLabel(gap.h + gap.n);
    facts.push(t("pf.hour.gap9a", { from: formatHourLabel(gap.h), to, n: gap.n }), t("pf.hour.gap9b", { from: formatHourLabel(gap.h), to }));
  } else if (gap && gap.n >= 5) {
    const to = formatHourLabel(gap.h + gap.n);
    facts.push(t("pf.hour.gap5a", { from: formatHourLabel(gap.h), to, n: gap.n }), t("pf.hour.gap5b", { from: formatHourLabel(gap.h), to }));
  } else if (gap && gap.n >= 2) {
    const to = formatHourLabel(gap.h + gap.n);
    facts.push(t("pf.hour.gap2a", { from: formatHourLabel(gap.h), to, n: gap.n }), t("pf.hour.gap2b", { from: formatHourLabel(gap.h), to, n: gap.n }));
  } else if (gap && gap.n === 1) {
    facts.push(t("pf.hour.gap1", { from: formatHourLabel(gap.h) }));
  } else if (ht.every(Boolean)) {
    facts.push(t("pf.hour.all24a"), t("pf.hour.all24b"), t("pf.hour.all24c"), t("pf.hour.all24d"));
  }
  const msgPeak = a.hours.some(Boolean) ? a.hours.indexOf(Math.max(...a.hours)) : null;
  if (msgPeak !== null && msgPeak !== a.peak) {
    facts.push(t("pf.hour.msgPeak1", { msgPeak: formatHourLabel(msgPeak), peak }), t("pf.hour.msgPeak2", { msgPeak: formatHourLabel(msgPeak), peak }));
  }
  const week = new Array(7).fill(0);
  for (const [key, d] of a.days) if (key >= a.range.start && key <= a.range.end) week[pfDate(key).getDay()] += d.v[0];
  const weekTotal = week.reduce((x, y) => x + y, 0);
  if (weekTotal > 0) {
    const weekend = Math.round(100 * (week[0] + week[6]) / weekTotal);
    if (weekend >= 35) facts.push(t("pf.hour.wknd35a", { pct: weekend }), t("pf.hour.wknd35b", { pct: weekend }));
    else if (weekend >= 15) facts.push(t("pf.hour.wknd15a", { pct: weekend }), t("pf.hour.wknd15b", { pct: weekend }));
    else if (weekend >= 5) facts.push(t("pf.hour.wknd5", { pct: weekend }));
    else if (a.active >= 10 && a.span >= 14) facts.push(t("pf.hour.wknd0"));
    const dayNames = [0, 1, 2, 3, 4, 5, 6].map(i => t(`common.weekday.${i}`));
    const best = week.indexOf(Math.max(...week));
    const bestPct = pfPct(100 * week[best] / weekTotal);
    if (best === 0 || best === 6) facts.push(t("pf.hour.bestWknd", { day: dayNames[best], pct: bestPct }));
    else if (best === 1) facts.push(t("pf.hour.bestMon", { pct: bestPct }));
    else if (best === 5) facts.push(t("pf.hour.bestFri", { pct: bestPct }));
    else facts.push(t("pf.hour.bestOther", { day: dayNames[best], pct: bestPct }));
    const quiet = week.indexOf(Math.min(...week));
    if (quiet !== best && a.span >= 14) {
      facts.push(t("pf.hour.quietDay", { day: dayNames[quiet], pct: pfPct(100 * week[quiet] / weekTotal) }));
    }
  }
  if (a.longest && a.longest.s[2] >= 60) {  // sin duración la frase salía con un guion en su sitio
    const dur = pfDuration(a.longest.s[2]), time = pfClockTime(a.longest.s[1]);
    if (a.longest.s[2] >= 6 * 3600) facts.push(t("pf.hour.sess6", { dur, time }));
    else if (a.longest.s[2] >= 4 * 3600) facts.push(t("pf.hour.sess4", { dur, time }));
    else if (a.longest.s[2] >= 2 * 3600) facts.push(t("pf.hour.sess2", { dur, time }));
    else facts.push(t("pf.hour.sessShort", { dur, time }));
  }
  if (a.sessions && a.active) {
    const perDay = a.sessions / a.active;
    if (perDay >= 8) facts.push(t("pf.hour.perDay8", { n: pfTimes(perDay) }));
    else if (perDay >= 5) facts.push(t("pf.hour.perDay5", { n: pfTimes(perDay) }));
    else facts.push(t("pf.hour.perDayLow", { n: pfTimes(perDay) }));
  }
  if (a.maxDay) facts.push(t("pf.hour.recordDay", { day: pfLongDay(a.maxDay.key), tokens: compact(a.maxDay.t) }));
  return facts;
}

export function pfHourLine(a) {
  if (a.peak === null) return "";
  const [until, count] = PF_CHRONO_SPEC.find(([u]) => a.peak < u);
  const titles = Array.from({ length: count }, (_, idx) => t(`pf.chrono.${until}.${idx}`, { h: formatHourLabel(a.peak) }));
  const title = pfPick(titles, a);
  const fact = pfPick(pfHourFacts(a), a, 3);
  return fact ? `${title} ${fact}` : title;
}

export const pfCalm = matchMedia("(prefers-reduced-motion: reduce)");
let pfRotateTimer = null;
const pfSwapTimers = new Map();
export const pfRotating = [
  ["pfFun", () => pfFunLine(state.pfLast)],
  ["pfHourText", () => pfHourLine(state.pfLast)],
];

export function pfRotate() {
  if (!state.pfLast) return;
  pfTick++;
  for (const [id, line] of pfRotating) {
    const el = byId(id);
    if (pfCalm.matches) { el.textContent = line(); continue; }
    el.classList.add("pf-swap");
    clearTimeout(pfSwapTimers.get(el));
    pfSwapTimers.set(el, setTimeout(() => {
      pfSwapTimers.delete(el);
      if (profileMotionVisible()) el.textContent = line();
      el.classList.remove("pf-swap");
    }, 220));
  }
}

export function profileMotionVisible() {
  return state.view === "perfil" && state.panelActive && !document.hidden &&
    !!state.pfLast && !byId("pfUsagePanel").hidden;
}

export function syncProfileMotion(restart = false) {
  const active = !pfCalm.matches && profileMotionVisible();
  if (!active || restart === true) {
    clearInterval(pfRotateTimer);
    pfRotateTimer = null;
  }
  if (!active) {
    for (const [el, timer] of pfSwapTimers) {
      clearTimeout(timer);
      el.classList.remove("pf-swap");
    }
    pfSwapTimers.clear();
    return;
  }
  if (pfRotateTimer === null) pfRotateTimer = setInterval(() => {
    if (!profileMotionVisible()) { syncProfileMotion(); return; }
    if (pfRotating.some(([id]) => byId(id).matches(":hover, :focus"))) return;
    pfRotate();
  }, PF_ROTATE_MS);
}
