#!/usr/bin/env python3
"""
Sentinel-1 TOPS InSAR pipeline: SNAP gpt graphs + snaphu, step by step.
All settings live in a .properties file. See README.txt for the full guide.

Usage:
  python3 run_insar.py my.properties                      # all steps
  python3 run_insar.py my.properties --only coreg         # one step
  python3 run_insar.py my.properties --from deburst       # this step and all after it
  python3 run_insar.py my.properties --from ifg --to subset
  python3 run_insar.py my.properties --dry-run            # print commands, run nothing
  python3 run_insar.py my.properties --list               # show steps

Steps (in order):
  coreg      Split, Orbit, Back-Geocoding, ESD -> coregistered stack (_Orb_Stack)
  ifg        one interferogram per entry in 'interferograms'
             (main one gets an elevation band if main_ifg_output_elevation = true)
  deburst    TOPSAR-Deburst
  multilook  Multilook
  subset     cut to the lon/lat box (if subset = true)
  coh_tc     terrain correction of the coherence band
  filter     Goldstein filter, one product per alpha
  export     SNAPHU export, one folder per alpha
  unwrap     run snaphu (command taken from snaphu.conf)
  import     SNAPHU import -> unwrapped product
  mask       coherence mask, one product per alpha x threshold
  disp       phase to displacement (unmasked + masked)
  tc         terrain correction of the products listed in 'tc_products'
"""
import argparse
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

STEPS = ["coreg", "ifg", "deburst", "multilook", "subset", "coh_tc",
         "filter", "export", "unwrap", "import", "mask", "disp", "tc"]
GRAPHS = Path(__file__).resolve().parent / "graphs"


# ---------------------------------------------------------------- helpers
def read_properties(path):
    props = {}
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        props[key.strip()] = value.strip()
    return props


def as_list(text):
    return [v.strip() for v in text.split(",") if v.strip()]


def is_true(key):
    return P.get(key, "false").lower() == "true"


def tag(value):
    """'0.4' -> '04', '0.35' -> '035' (used in file names)."""
    return value.replace(".", "")


def parse_interferograms(text):
    """'real:flat+topo, flat:flat, none:-'  ->  {'real': (True, True), ...}"""
    out = {}
    for item in as_list(text):
        name, _, remove = item.partition(":")
        parts = {p.strip().lower() for p in remove.split("+")}
        unknown = parts - {"flat", "topo", "-", ""}
        if unknown:
            sys.exit(f"ERROR in 'interferograms': unknown word {unknown} in '{item}'")
        out[name.strip()] = ("flat" in parts, "topo" in parts)
    return out


def run(cmd, cwd=None):
    print("\n>>> " + " ".join(f'"{c}"' if " " in c else c for c in cmd), flush=True)
    if DRY:
        return
    subprocess.run(cmd, cwd=cwd, check=True)  # stops the script if a step fails


def gpt(graph, **params):
    cmd = [P["gpt"], str(GRAPHS / graph), "-e", "-c", P["gpt_cache"], "-q", P["gpt_threads"]]
    cmd += [f"-P{k}={v}" for k, v in params.items()]
    run(cmd)


def band_info(dim):
    """Band names and units from a BEAM-DIMAP .dim file."""
    root = ET.parse(dim).getroot()
    return {s.findtext("BAND_NAME"): (s.findtext("PHYSICAL_UNIT") or "")
            for s in root.iter("Spectral_Band_Info")}


def find_band(bands, prefix, dim):
    hits = [b for b in bands if b.lower().startswith(prefix.lower())]
    if not hits:
        sys.exit(f"ERROR: no band starting with '{prefix}' in {dim}\nBands: {list(bands)}")
    return hits[0]


# ---------------------------------------------------------------- file names
class Names:
    """All file names in one place.
    The main interferogram keeps the short names (_Deb_ML, _Deb_ML_Sub, ...);
    the extra interferograms get their name at the end (_Deb_ML_flat, ...)."""

    def __init__(self):
        self.out = Path(P["output_dir"])
        self.pre = P.get("name_prefix") or Path(P["master"]).name.replace(".zip", "")
        self.base = f"{self.pre}_Orb_Stack_Ifg"

    def f(self, suffix):
        return str(self.out / f"{self.base}{suffix}.dim")

    def _x(self, name):                       # suffix for extra interferograms
        return "" if name == MAIN else f"_{name}"

    def stack(self):              return str(self.out / f"{self.pre}_Orb_Stack.dim")
    def ifg(self, name):          return self.f(f"_{name}")
    def deb(self, name):          return self.f(f"_Deb_{name}")
    def ml(self, name):           return self.f(f"_Deb_ML{self._x(name)}")
    def sub(self, name):          return self.f(f"_Deb_ML_Sub{self._x(name)}")

    def last(self, name):
        """Last radar-geometry product before filtering: subset or multilook."""
        return self.sub(name) if is_true("subset") else self.ml(name)

    def work(self):               return self.last(MAIN)
    def flt(self, a):             return self.add(self.work(), f"_Flt_{tag(a)}")
    def snaphu_dir(self, a):      return self.out / f"snaphu_Flt_{tag(a)}"
    def unw(self, a):             return self.add(self.work(), f"_Flt_{tag(a)}_Unw")
    def msk(self, a, t):          return self.add(self.work(), f"_Flt_{tag(a)}_Unw_Msk{tag(t)}")

    @staticmethod
    def add(dim, suffix, ext=".dim"):
        return dim[:-4] + suffix + ext

    def tc(self, dim):
        ext = ".tif" if P["tc_format"].lower().startswith("geotiff") else ".dim"
        return self.add(dim, "_TC", ext)


def ifgs_up_to(level):
    """Interferograms that are processed at this level (main + extras if allowed)."""
    order = ["ifg", "deburst", "multilook", "subset"]
    until = P.get("extra_ifgs_until", "ifg")
    extras = [x for x in IFGS if x != MAIN and order.index(level) <= order.index(until)]
    return [MAIN] + extras


# ---------------------------------------------------------------- steps
def step_coreg(n):
    gpt("1a_coregistration.xml",
        master=P["master"], slave=P["slave"],
        subswath=P["subswath"], pol=P["polarisation"],
        firstBurst=P["first_burst"], lastBurst=P["last_burst"],
        orbitType=P["orbit_type"], orbitPolyDegree=P["orbit_poly_degree"],
        dem=P["dem"], demResampling=P["dem_resampling"], imgResampling=P["coreg_resampling"],
        esdCohThreshold=P["esd_coh_threshold"], esdBlocks=P["esd_blocks_per_overlap"],
        output=n.stack())


def step_ifg(n):
    for name in IFGS:                           # all interferograms are always formed
        flat, topo = IFGS[name]
        elev = name == MAIN and is_true("main_ifg_output_elevation")
        gpt("1b_interferogram.xml", input=n.stack(), outputElevation=str(elev).lower(),
            flat=str(flat).lower(), topo=str(topo).lower(), dem=P["dem"],
            srpPolyDegree=P["srp_poly_degree"], srpPoints=P["srp_points"],
            ifgOrbitDegree=P["ifg_orbit_degree"],
            cohWinAz=P["coh_win_az"], cohWinRg=P["coh_win_rg"],
            cohSquarePixel=P["coh_square_pixel"],
            output=n.ifg(name))


def step_deburst(n):
    for name in ifgs_up_to("deburst"):
        gpt("1c_deburst.xml", input=n.ifg(name), output=n.deb(name))


def step_multilook(n):
    for name in ifgs_up_to("multilook"):
        gpt("1d_multilook.xml", input=n.deb(name),
            rgLooks=P["range_looks"], azLooks=P["azimuth_looks"],
            grSquarePixel=P["gr_square_pixel"], output=n.ml(name))


def step_subset(n):
    if not is_true("subset"):
        print("subset = false -> skipped, using the full multilooked image")
        return
    x0, x1, y0, y1 = P["lon_min"], P["lon_max"], P["lat_min"], P["lat_max"]
    wkt = f"POLYGON(({x0} {y1}, {x1} {y1}, {x1} {y0}, {x0} {y0}, {x0} {y1}))"
    for name in ifgs_up_to("subset"):
        gpt("2a_subset.xml", input=n.ml(name), geoRegion=wkt, output=n.sub(name))


def tc(n, dim, out, bands=""):
    gpt("7_terrain_correction.xml",
        input=dim, sourceBands=bands, dem=P["dem"],
        demResampling=P["dem_resampling"], imgResampling=P["tc_img_resampling"],
        pixelSpacing=P["pixel_spacing_m"], mapProjection=P["map_projection"],
        nodataAtSea=P["nodata_at_sea"], saveDEM=P.get("tc_save_dem", "false"),
        format=P["tc_format"], output=out)


def step_coh_tc(n):
    src = n.work()
    coh = "coh_X" if DRY else find_band(band_info(src), "coh", src)
    tc(n, src, n.tc(n.add(src, "_coh")), bands=coh)


def step_filter(n):
    for a in ALPHAS:
        gpt("2_goldstein.xml", input=n.work(), alpha=a,
            adaptiveAlpha=P.get("filter_adaptive_alpha", "false"),
            fftSize=P["fft_size"], winSize=P["filter_window"],
            useCohMask=P["filter_use_coh_mask"], filtCohThreshold=P["filter_coh_threshold"],
            output=n.flt(a))


def step_export(n):
    for a in ALPHAS:
        folder = n.snaphu_dir(a)
        if not DRY:
            shutil.rmtree(folder, ignore_errors=True)  # old files would confuse 'import'
            folder.mkdir(parents=True)
        gpt("3_snaphu_export.xml", input=n.flt(a), targetFolder=str(folder),
            statCostMode=P["stat_cost_mode"], initMethod=P["init_method"],
            tileRows=P["tile_rows"], tileCols=P["tile_cols"], nProc=P["snaphu_processors"],
            rowOverlap=P["row_overlap"], colOverlap=P["col_overlap"],
            tileCostThreshold=P["tile_cost_threshold"])


def snaphu_conf(n, a):
    hits = list(n.snaphu_dir(a).rglob("snaphu.conf"))
    if not hits:
        sys.exit(f"ERROR: no snaphu.conf in {n.snaphu_dir(a)} - run step 'export' first")
    return hits[0]


def step_unwrap(n):
    for a in ALPHAS:
        if DRY:
            run([P["snaphu"], "-f", "snaphu.conf", "<phase.img>", "<width>"])
            continue
        conf = snaphu_conf(n, a)
        # snaphu.conf contains a comment line like: snaphu -f snaphu.conf Phase_ifg_....img 1262
        m = re.search(r"snaphu\s+-f\s+\S+\s+\S+\s+\d+", conf.read_text())
        if not m:
            sys.exit(f"ERROR: no snaphu command line found in {conf}")
        cmd = m.group(0).split()
        cmd[0] = P["snaphu"]
        run(cmd, cwd=conf.parent)


def step_import(n):
    for a in ALPHAS:
        if DRY:
            hdr = "<UnwPhase_*.hdr>"
        else:
            hits = list(snaphu_conf(n, a).parent.glob("UnwPhase*.hdr"))
            if not hits:
                sys.exit(f"ERROR: no UnwPhase*.hdr for alpha {a} - did 'unwrap' finish?")
            hdr = str(hits[0])
        gpt("4_snaphu_import.xml", wrapped=n.flt(a), unwrappedHdr=hdr, output=n.unw(a))


def step_mask(n):
    for a in ALPHAS:
        if DRY:
            unw, coh, unit = "Unw_Phase_X", "coh_X", ""
        else:
            bands = band_info(n.unw(a))
            unw = find_band(bands, "Unw_Phase", n.unw(a))
            coh = find_band(bands, "coh", n.unw(a))
            unit = bands[unw]  # keep the unit so PhaseToDisplacement recognises the band
        for t in THRESHOLDS:
            gpt("5_coherence_mask.xml", input=n.unw(a), bandName=unw, unit=unit,
                expression=f"{coh} >= {t} ? {unw} : NaN", output=n.msk(a, t))


def step_disp(n):
    for a in ALPHAS:
        for src in [n.unw(a)] + [n.msk(a, t) for t in THRESHOLDS]:
            gpt("6_phase_to_displacement.xml", input=src, output=n.add(src, "_Disp"))


def step_tc(n):
    """Always name the bands to correct, so extra bands (e.g. elevation) are not
    terrain-corrected twice (tc_save_dem adds its own 'elevation' band)."""
    wanted = set(as_list(P.get("tc_products", "disp, disp_msk")))

    def bands(dim, *prefixes):
        if DRY:
            return ",".join(f"{x}_X" for x in prefixes)
        b = band_info(dim)
        return ",".join(find_band(b, x, dim) for x in prefixes)

    for a in ALPHAS:
        jobs = []                                            # (source, bands)
        if "unw" in wanted:
            jobs.append((n.unw(a), bands(n.unw(a), "Unw_Phase", "coh")))
        if "unw_msk" in wanted:
            jobs += [(n.msk(a, t), bands(n.msk(a, t), "Unw_Phase")) for t in THRESHOLDS]
        if "disp" in wanted:
            d = n.add(n.unw(a), "_Disp")
            jobs.append((d, bands(d, "displacement")))
        if "disp_msk" in wanted:
            for t in THRESHOLDS:
                d = n.add(n.msk(a, t), "_Disp")
                jobs.append((d, bands(d, "displacement")))
        for src, b in jobs:
            tc(n, src, n.tc(src), bands=b)


# ---------------------------------------------------------------- main
def main():
    global P, DRY, ALPHAS, THRESHOLDS, IFGS, MAIN
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("properties")
    ap.add_argument("--from", dest="start", choices=STEPS, default=STEPS[0])
    ap.add_argument("--to", dest="end", choices=STEPS, default=STEPS[-1])
    ap.add_argument("--only", choices=STEPS)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--list", action="store_true", help="show the steps and exit")
    args = ap.parse_args()
    if args.list:
        print(__doc__.split("Steps (in order):")[1])
        return

    P = read_properties(args.properties)
    DRY = args.dry_run
    ALPHAS = as_list(P["alphas"])
    THRESHOLDS = as_list(P["coh_thresholds"])
    IFGS = parse_interferograms(P["interferograms"])
    MAIN = P["main_interferogram"]
    if MAIN not in IFGS:
        sys.exit(f"ERROR: main_interferogram '{MAIN}' is not in 'interferograms'")

    n = Names()
    if not DRY:
        n.out.mkdir(parents=True, exist_ok=True)

    todo = [args.only] if args.only else STEPS[STEPS.index(args.start):STEPS.index(args.end) + 1]
    for s in todo:
        print(f"\n================ STEP: {s} ================", flush=True)
        globals()[f"step_{s}"](n)
    print("\nDone.")


if __name__ == "__main__":
    main()
