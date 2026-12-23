
## About this pipeline

I created this pipeline for my university project (InSAR module, University of Potsdam),
because the SNAP desktop app was slow and often crashed with large amounts of data.
Running SNAP's Graph Processing Tool (gpt) from a Python script is more stable and
reproducible, and it lets me re-run single steps without starting again.

Even though it was made for a university project, the pipeline is flexible: every
processing step and parameter can be adjusted or changed in the `.properties` file.

- `workflow/` – the workflow I used for my project (Erta 'Ale, Sentinel-1, January 2017)
- `figures/` – my output figures


=====================================================================
 InSAR pipeline (Sentinel-1 TOPS, SNAP gpt + snaphu) - User guide
=====================================================================

FILES
  run_insar.py              the script that runs every step
  <project>.properties      ALL settings of one project (copy it for a new project)
  graphs/*.xml              SNAP graph templates - do not edit
  README.txt                this guide

The script only needs plain Python 3 (no extra packages), SNAP (gpt) and snaphu.

---------------------------------------------------------------------
1. PROGRAM PATHS (gpt and snaphu)
---------------------------------------------------------------------
gpt    = SNAP's command-line tool ("Graph Processing Tool"). It runs the same
         operators as the SNAP GUI, without opening the GUI. Installed with SNAP.
snaphu = phase-unwrapping program from Stanford University. It is NOT part of
         SNAP; SNAP downloads it as a plugin into ~/.snap/auxdata/.

Both must be written as FULL PATHS in the .properties file.

Find the path:
  Linux / macOS :  which gpt
  Windows       :  where gpt          (in "Command Prompt")

Typical locations (depend on how/where SNAP was installed and its version):
  Linux   gpt    : /usr/local/bin/gpt   or   ~/esa-snap/bin/gpt
          snaphu : ~/.snap/auxdata/snaphu-v2.0.x_linux/bin/snaphu
  macOS   gpt    : /Applications/esa-snap/bin/gpt
          snaphu : ~/.snap/auxdata/snaphu-v2.0.x_mac/bin/snaphu
  Windows gpt    : C:\Program Files\esa-snap\bin\gpt.exe
          snaphu : C:\Users\<name>\.snap\auxdata\snaphu-v2.0.x_win64\bin\snaphu.exe
  (older SNAP versions use the folder name "snap" instead of "esa-snap")

Linux / macOS: if snaphu stops with "Permission denied", make it executable:
  chmod u+x <full path to snaphu>

gpt_cache   : RAM for gpt (e.g. 8G). Use about 50-70 % of the computer's RAM.
gpt_threads : number of CPU cores gpt may use.

Python command:
  Linux / macOS :  python3 run_insar.py ...
  Windows       :  python run_insar.py ...      (or: py run_insar.py ...)

---------------------------------------------------------------------
2. STEPS (in this order)
---------------------------------------------------------------------
  coreg      Split + Apply Orbit + Back-Geocoding + ESD -> <prefix>_Orb_Stack.dim
  ifg        interferograms listed in 'interferograms'   -> _Orb_Stack_Ifg_<name>
             (main one + 'elevation' band if main_ifg_output_elevation = true)
  deburst    TOPSAR-Deburst                               -> _Ifg_Deb_<name>
  multilook  Multilook                                    -> _Ifg_Deb_ML
  subset     lon/lat box (only if subset = true)          -> _Ifg_Deb_ML_Sub
  coh_tc     terrain correction of coherence              -> ..._coh_TC
  filter     Goldstein filter, one per alpha              -> ..._Flt_04
  export     SNAPHU export, one folder per alpha          -> snaphu_Flt_04/
  unwrap     runs snaphu                                  -> UnwPhase_*.img
  import     SNAPHU import (unwrapped phase)              -> ..._Flt_04_Unw
  mask       coherence mask, one per alpha x threshold    -> ..._Unw_Msk035
  disp       phase to displacement (unmasked + masked)    -> ..._Unw_Disp, ..._Msk035_Disp
  tc         terrain correction (see 'tc_products')       -> ..._TC

Names: the MAIN interferogram keeps short names (_Deb_ML, _Deb_ML_Sub, ...).
Extra interferograms get their name at the end (_Deb_ML_flat, _Deb_ML_Sub_flat).

Show the list at any time:   python3 run_insar.py my.properties --list

---------------------------------------------------------------------
3. RUNNING ONLY PART OF THE PIPELINE
---------------------------------------------------------------------
Options:
  --only STEP          run exactly one step
  --from STEP          run STEP and every step after it
  --to STEP            stop after STEP (combine with --from)
  --dry-run            print the commands, run nothing (always try this first)

Each step READS the files written by the step before it. A step can only run
if those files already exist.

Examples
  Everything                            python3 run_insar.py my.properties
  Only coregistration                   python3 run_insar.py my.properties --only coreg
  Only interferogram generation         python3 run_insar.py my.properties --only ifg
  Coregistration up to interferograms   python3 run_insar.py my.properties --to ifg
  Everything after debursting           python3 run_insar.py my.properties --from multilook
  Deburst and everything after it       python3 run_insar.py my.properties --from deburst
  From deburst to subset only           python3 run_insar.py my.properties --from deburst --to subset
  Only unwrapping (snaphu)              python3 run_insar.py my.properties --only unwrap

Save a log of every run (Linux / macOS):
  python3 run_insar.py my.properties --from filter 2>&1 | tee log_filter.txt

---------------------------------------------------------------------
4. WHAT TO RE-RUN WHEN YOU CHANGE A SETTING
---------------------------------------------------------------------
  Changed setting                              Command
  -------------------------------------------  ------------------------------
  master / slave / swath / bursts / DEM        everything (--from coreg)
  interferograms (add / remove / change)       --from ifg
  range_looks / azimuth_looks                  --from multilook
  subset box                                   --from subset
  alphas / Goldstein settings                  --from filter
  main_ifg_output_elevation                    --from ifg
  SNAPHU settings (tiles, cost mode)           --from export
  coh_thresholds                               --from mask
  tc_products / map projection / pixel size    --only tc   (and --only coh_tc)

Tip: you do not need to re-run old alphas or thresholds. Write only the new
value in the list (e.g. coh_thresholds = 0.35); old files are kept.

---------------------------------------------------------------------
5. NEW PROJECT
---------------------------------------------------------------------
  1. Copy the .properties file, e.g. cp ErtaAle_params.properties Etna.properties
  2. Edit: master, slave, output_dir, subswath, bursts, subset box, alphas ...
  3. python3 run_insar.py Etna.properties --dry-run
  4. python3 run_insar.py Etna.properties --only coreg   (longest step, check it)
  5. python3 run_insar.py Etna.properties --from ifg

---------------------------------------------------------------------
6. COMMON PROBLEMS
---------------------------------------------------------------------
  After a SNAP update, default values of operators can change. Write the SNAP
  version in your report (gpt --diag) and compare new results with old ones.

  "SLF4J: Failed to load class ..."   harmless Java logging message, ignore it
  snaphu "Permission denied"          chmod u+x <path to snaphu>
  gpt shows no progress for a long time
                                      first run downloads orbit + DEM files;
                                      check internet and ~/.snap/auxdata/
  Out of memory / very slow           lower gpt_cache or use a subset
  "no snaphu.conf"                    run --only export first
  "no UnwPhase*.hdr"                  unwrapping failed; check the snaphu output
  Empty subset                        the bursts do not cover the lon/lat box
  All Goldstein outputs identical for different alphas
                                      SNAP >= 14 uses adaptive alpha by default;
                                      set filter_adaptive_alpha = false
  Tiles / chessboard pattern after unwrapping
                                      fewer tiles or larger overlap (step 8 in
                                      the .properties file)
