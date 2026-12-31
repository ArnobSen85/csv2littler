#!/usr/bin/env bash
# assimilate.sh: put surface observations from a CSV into wrfinput, between real.exe and wrf.exe
# Part of csv2littler. Copyright (c) 2026 Arnob Kumar Sen, MIT licence.
set -euo pipefail

usage() {
cat <<'HELP'
Usage: bash assimilate.sh OBSERVATIONS.csv [options]

Run it in the folder where real.exe wrote wrfinput_d01 and wrfbdy_d01:

  mpirun -n 4 ./real.exe
  bash /path/to/csv2littler/assimilate.sh observations.csv
  mpirun -n 4 ./wrf.exe

It checks the CSV, converts it to little_R, runs OBSPROC, WRFDA (3DVAR) and the
boundary update, then replaces wrfinput and wrfbdy. The originals are kept as
wrfinput_d01.before_da and wrfbdy_d01.before_da. If any step fails, nothing is
replaced. The date, grid and physics are read from wrfinput, so there are no
namelists to write.

Options:
  -n N              processors for WRFDA (default 4)
  --wrfda DIR       WRFDA folder (default: $WRFDA_DIR, or a WRFDA folder beside WRF)
  --domain N        assimilate into wrfinput_d0N (default 1)
  --window HOURS    use observations up to this many hours from the start time (default 1)
  -y, --yes         do not stop to ask when the check finds something
  -h, --help        show this help

Passed on to the CSV check: --stations FILE, --utc-offset HOURS,
--date-order DMY|MDY|YMD, --column FIELD=HEADER

A file whose name ends in _checked.csv is taken as already checked.
HELP
}

die()  { printf '\nStopped: %s\n' "$1" >&2; shift; [ $# -eq 0 ] || printf '%s\n' "$@" >&2
         echo "wrfinput and wrfbdy were not changed." >&2; exit 1; }
step() { printf '\n== %s\n' "$*"; }

csv="" np=4 wrfda="${WRFDA_DIR:-}" dom=1 window=1 yes=0 pass=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    -y|--yes)  yes=1; shift ;;
    -n|--wrfda|--domain|--window|--stations|--utc-offset|--date-order|--column)
      [ $# -ge 2 ] || die "$1 needs a value."
      case "$1" in
        -n) np=$2 ;; --wrfda) wrfda=$2 ;; --domain) dom=$2 ;; --window) window=$2 ;;
        *) pass+=("$1" "$2") ;;
      esac
      shift 2 ;;
    -*) die "Unknown option $1. See assimilate.sh --help." ;;
    *)  [ -z "$csv" ] || die "Give one CSV file, not two ($csv and $1)."
        csv=$1; shift ;;
  esac
done
[ -n "$csv" ] || { usage; exit 2; }
[[ $np =~ ^[1-9][0-9]*$ ]]        || die "-n needs a whole number, not '$np'."
[[ $dom =~ ^[1-9]$ ]]             || die "--domain needs a number from 1 to 9, not '$dom'."
[[ $window =~ ^([1-9]|1[0-2])$ ]] || die "--window needs whole hours from 1 to 12, not '$window'."
[ -f "$csv" ] || die "There is no file $csv."

# ---------------------------------------------------------------- find everything
here=$(dirname "$(readlink -f "$0")")
command -v python3 >/dev/null || die "python3 is not installed."
if   [ -f "$here/csv2littler/__init__.py" ]; then tool=(env "PYTHONPATH=$here" python3 -m csv2littler)
elif [ -f "$here/csv2littler.py" ];          then tool=(python3 "$here/csv2littler.py")
elif command -v csv2littler >/dev/null;      then tool=(csv2littler)
else die "Cannot find csv2littler. Keep assimilate.sh inside the csv2littler folder."; fi

input=wrfinput_d0$dom bdy=wrfbdy_d01
[ -f "$input" ] || die "There is no $input here. Run this in the folder where real.exe ran."
[ "$dom" -gt 1 ] || [ -f "$bdy" ] || die "There is no $bdy here. Run this in the folder where real.exe ran."

if [ -z "$wrfda" ]; then
  for d in ../../../WRFDA ../../WRFDA ../WRFDA "$HOME/WRFDA"; do
    if [ -f "$d/var/build/da_wrfvar.exe" ]; then wrfda=$d; break; fi
  done
  [ -n "$wrfda" ] || die "Cannot find WRFDA. Add --wrfda /path/to/WRFDA."
fi
[ -d "$wrfda" ] || die "There is no folder $wrfda."
wrfda=$(readlink -f "$wrfda")
for f in var/build/da_wrfvar.exe var/build/da_update_bc.exe var/obsproc/src/obsproc.exe \
         var/obsproc/obserr.txt var/run/be.dat.cv3 run/LANDUSE.TBL; do
  [ -f "$wrfda/$f" ] || die "$wrfda has no $f. Is WRFDA compiled?"
done

ncdump=$(command -v ncdump || true)
if [ -z "$ncdump" ] && [ -x "${NETCDF:-/none}/bin/ncdump" ]; then ncdump=$NETCDF/bin/ncdump; fi
[ -n "$ncdump" ] || die "Cannot find ncdump. Set NETCDF to your NetCDF folder."

# ---------------------------------------------------------------- read the model start
# att NAME [DEFAULT]: a global attribute from the header in $head
att() {
  local v
  v=$(sed -n "s/^[[:space:]]*:$1 = \(.*\) ;\$/\1/p" <<<"$head" | tr -d '"' | sed 's/f$//')
  [ -n "$v" ] || v=${2-}
  [ -n "$v" ] || die "$input has no $1."
  printf '%s' "$v"
}
# var FILE NAME [DEFAULT]: the first value of a variable
var() {
  local v
  v=$("$ncdump" -v "$2" "$1" 2>/dev/null | sed -n '/^data:/,$p' | tr -d '\n"' |
      sed -n "s/.*[[:space:]]$2 = *\([^,;]*[^,; ]\).*/\1/p") || v=""
  if [ -z "$v" ] || [ "$v" = _ ]; then v=${3-}; fi
  printf '%s' "$v"
}

source=$input bdysource=$bdy
head=$("$ncdump" -h "$input" 2>/dev/null) || die "Cannot read $input. Did real.exe finish?"
if [[ $(att TITLE none) != *REAL_EM* ]]; then
  # Already an analysis: start again from the original, so nothing is assimilated twice
  [ -f "$input.before_da" ] || die "$input was not written by real.exe, and there is no $input.before_da." \
                                   "Run real.exe again first."
  source=$input.before_da
  if [ "$dom" -eq 1 ]; then
    bdysource=$bdy.before_da
    [ -f "$bdysource" ] || die "There is no $bdysource. Run real.exe again first."
  fi
  head=$("$ncdump" -h "$source" 2>/dev/null) || die "Cannot read $source."
fi

now=$(var "$source" Times)
[[ $now =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9:]{8}$ ]] || die "Cannot read the time in $source."
[ "$(var "$input" Times)" = "$now" ] || die "$input and $source are for different times. Run real.exe again."
if [ "$dom" -eq 1 ]; then
  bdytime=$(var "$bdysource" Times)
  [ "$bdytime" = "$now" ] || die "$source is for $now, but $bdysource starts at ${bdytime:-an unknown time}." \
                                 "Run real.exe again."
fi
epoch=$(date -u -d "${now/_/ }" +%s)
stamp() { date -u -d "@$1" +%Y-%m-%d_%H:%M:%S; }
from=$(stamp $((epoch - window * 3600)))
to=$(stamp $((epoch + window * 3600)))

declare -A g
for k in WEST-EAST_GRID_DIMENSION SOUTH-NORTH_GRID_DIMENSION BOTTOM-TOP_GRID_DIMENSION DX DY \
         MAP_PROJ CEN_LAT CEN_LON TRUELAT1 TRUELAT2 MOAD_CEN_LAT STAND_LON \
         MP_PHYSICS RA_LW_PHYSICS RA_SW_PHYSICS SF_SFCLAY_PHYSICS SF_SURFACE_PHYSICS \
         BL_PBL_PHYSICS CU_PHYSICS; do
  g[$k]=$(att "$k")
done
we=${g[WEST-EAST_GRID_DIMENSION]} sn=${g[SOUTH-NORTH_GRID_DIMENSION]}
km=$(awk -v dx="${g[DX]}" 'BEGIN {print dx / 1000}')
[[ ${g[MAP_PROJ]} == [123] ]] || die "Only Lambert, polar stereographic and Mercator domains are supported."
soil=$(sed -n 's/^[[:space:]]*soil_layers_stag = \([0-9]*\).*/\1/p' <<<"$head")

work=da_$(date -u -d "@$epoch" +%Y%m%d%H)_d0$dom
mkdir -p "$work"
echo "csv2littler: $csv into $input"
echo "Time ${now/_/ } UTC, $((we - 1)) x $((sn - 1)) points, $km km. Working in $work."

# ---------------------------------------------------------------- 1, 2: the CSV
name=$(basename "$csv"); name=${name%.*}
if [[ $name == *_checked ]]; then
  checked=$csv
  step "1 of 5  Check: skipped, $csv is already checked"
else
  step "1 of 5  Check the CSV"
  checked=$work/${name}_checked.csv
  report=$work/${name}_report.txt
  "${tool[@]}" check "$csv" -o "$checked" ${pass[@]+"${pass[@]}"} >"$work/check.log" 2>&1 ||
    die "The CSV check failed." "$(tail -5 "$work/check.log")"
  sed -n '/^Rows read/,/^Times/p' "$report"
  sed -n '/^Please check:/,/^$/p;/^Rows left out:$/,/^$/p' "$report"
  if grep -qE '^(Please check:|Rows left out:)$' "$report"; then
    echo "Full report: $report"
    if [ $yes -eq 0 ] && [ -t 0 ]; then
      read -r -p "Continue with these observations? [y/N] " answer
      [[ $answer == [yY]* ]] || die "You chose to stop." \
        "Correct $csv and run this again, or correct" \
        "$checked and give that file instead."
    fi
  fi
fi

step "2 of 5  Convert to little_R"
"${tool[@]}" convert "$checked" -o "$work/obs.little_r" >"$work/convert.log" 2>&1 ||
  die "The conversion failed." "$(tail -5 "$work/convert.log")"
grep -E '^Wrote' "$work/convert.log"

# ---------------------------------------------------------------- 3: OBSPROC
step "3 of 5  OBSPROC"
cat >"$work/namelist.obsproc" <<NML
&record1
 obs_gts_filename = 'obs.little_r',
 obs_err_filename = 'obserr.txt',
 gts_from_mmm_archive = .false.,
/
&record2
 time_window_min = '$from',
 time_analysis   = '$now',
 time_window_max = '$to',
/
&record3
 max_number_of_obs = 400000,
 fatal_if_exceed_max_obs = .true.,
/
&record4
 qc_test_vert_consistency = .true.,
 qc_test_convective_adj = .true.,
 qc_test_above_lid = .true.,
 remove_above_lid = .false.,
 domain_check_h = .true.,
 Thining_SATOB = .false.,
 Thining_SSMI = .false.,
 Thining_QSCAT = .false.,
 calc_psfc_from_qnh = .true.,
/
&record5
 print_gts_read = .true.,
 print_gpspw_read = .true.,
 print_recoverp = .true.,
 print_duplicate_loc = .true.,
 print_duplicate_time = .true.,
 print_recoverh = .true.,
 print_qc_vert = .true.,
 print_qc_conv = .true.,
 print_qc_lid = .true.,
 print_uncomplete = .true.,
/
&record6
 ptop = $(var "$source" P_TOP 5000),
 base_pres = $(var "$source" P00 100000),
 base_temp = $(var "$source" T00 290),
 base_lapse = $(var "$source" TLP 50),
 base_strat_temp = $(var "$source" TISO 200),
 base_tropo_pres = $(var "$source" P_STRAT 0),
/
&record7
 IPROJ = ${g[MAP_PROJ]},
 PHIC = ${g[CEN_LAT]},
 XLONC = ${g[CEN_LON]},
 TRUELAT1 = ${g[TRUELAT1]},
 TRUELAT2 = ${g[TRUELAT2]},
 MOAD_CEN_LAT = ${g[MOAD_CEN_LAT]},
 STANDARD_LON = ${g[STAND_LON]},
/
&record8
 IDD = 1,
 MAXNES = 1,
 NESTIX = $sn,
 NESTJX = $we,
 DIS = $km,
 NUMC = 1,
 NESTI = 1,
 NESTJ = 1,
/
&record9
 OUTPUT_OB_FORMAT = 2,
 use_for = '3DVAR',
 num_slots_past = 3,
 num_slots_ahead = 3,
 write_synop = .true., write_ship = .true., write_metar = .true., write_buoy = .true.,
 write_pilot = .true., write_sound = .true., write_amdar = .true., write_satem = .true.,
 write_satob = .true., write_airep = .true., write_gpspw = .true., write_gpsztd = .true.,
 write_gpsref = .true., write_gpseph = .true., write_ssmt1 = .true., write_ssmt2 = .true.,
 write_ssmi = .true., write_tovs = .true., write_qscat = .true., write_profl = .true.,
 write_bogus = .true., write_airs = .true.,
/
NML
cp -f "$wrfda/var/obsproc/obserr.txt" "$work/obserr.txt"
gts=$work/obs_gts_$now.3DVAR
rm -f "${work:?}/obs_gts_$now.3DVAR"
ulimit -s unlimited 2>/dev/null || true
(cd "$work" && "$wrfda/var/obsproc/src/obsproc.exe") >"$work/obsproc.log" 2>&1 || true
none() {
  die "OBSPROC kept no stations." \
    "They must be inside the domain and between ${from/_/ } and ${to/_/ } UTC." \
    "Look for OUT DOMAIN and OUT WINDOW in $work/obs_gts_read.diag."
}
if grep -q 'Number of observations for ingestion: *0$' "$work/obsproc.log"; then none; fi
[ -s "$gts" ] || die "OBSPROC did not finish. See $work/obsproc.log." "$(tail -5 "$work/obsproc.log")"
count=$(sed -n 's/^ *Total reports: *\([0-9]*\).*/\1/p' "$work/obsproc.log" | tail -1)
[ "${count:-0}" -gt 0 ] || none
echo "Kept $count reports between ${from/_/ } and ${to/_/ } UTC."

# ---------------------------------------------------------------- 4: WRFDA
step "4 of 5  WRFDA, 3DVAR on $np processor(s)"
date_parts() { date -u -d "@$epoch" "+$1_year=%Y, $1_month=%m, $1_day=%d, $1_hour=%H,"; }
cat >"$work/namelist.input" <<NML
&wrfvar1
print_detail_grad=false,
/
&wrfvar2
/
&wrfvar3
ob_format=2,
/
&wrfvar4
/
&wrfvar5
/
&wrfvar6
max_ext_its=1,
ntmax=50,
orthonorm_gradient=true,
/
&wrfvar7
cv_options=3,
/
$(for i in $(seq 8 17); do printf '&wrfvar%s\n/\n' "$i"; done)
&wrfvar18
analysis_date="$now.0000",
/
&wrfvar19
/
&wrfvar20
/
&wrfvar21
time_window_min="$from.0000",
/
&wrfvar22
time_window_max="$to.0000",
/
&time_control
$(date_parts start)
$(date_parts end)
/
&fdda
/
&domains
e_we=$we,
e_sn=$sn,
e_vert=${g[BOTTOM-TOP_GRID_DIMENSION]},
dx=${g[DX]},
dy=${g[DY]},
hypsometric_opt=$(att HYPSOMETRIC_OPT 2),
/
&dfi_control
/
&tc
/
&physics
mp_physics=${g[MP_PHYSICS]},
ra_lw_physics=${g[RA_LW_PHYSICS]},
ra_sw_physics=${g[RA_SW_PHYSICS]},
radt=15,
sf_sfclay_physics=${g[SF_SFCLAY_PHYSICS]},
sf_surface_physics=${g[SF_SURFACE_PHYSICS]},
bl_pbl_physics=${g[BL_PBL_PHYSICS]},
cu_physics=${g[CU_PHYSICS]},
cudt=0,
num_soil_layers=${soil:-4},
num_land_cat=$(att NUM_LAND_CAT 21),
mp_zero_out=2,
co2tf=0,
/
&scm
/
&dynamics
hybrid_opt=$(att HYBRID_OPT 0),
use_theta_m=$(att USE_THETA_M 0),
/
&bdy_control
/
&grib2
/
&fire
/
&namelist_quilt
/
&perturbation
/
NML
cp -fL "$source" "$work/fg"
ln -sfn "$(basename "$gts")" "$work/ob.ascii"
ln -sfn "$wrfda/var/run/be.dat.cv3" "$work/be.dat"
ln -sfn "$wrfda/run/LANDUSE.TBL" "$work/LANDUSE.TBL"
rm -f "${work:?}"/rsl.out.* "${work:?}"/rsl.error.* "${work:?}/wrfvar_output" "${work:?}/statistics"
run=("$wrfda/var/build/da_wrfvar.exe")
if [ "$np" -gt 1 ]; then
  command -v mpirun >/dev/null || die "Cannot find mpirun. Use -n 1, or add MPI to your PATH."
  run=(mpirun -n "$np" "${run[@]}")
fi
(cd "$work" && "${run[@]}") >"$work/da_wrfvar.log" 2>&1 </dev/null || true
log=$work/da_wrfvar.log
if [ -f "$work/rsl.out.0000" ]; then
  log=$work/rsl.out.0000
  tasks=$(find "$work" -name 'rsl.out.*' | wc -l)
  [ "$tasks" -eq "$np" ] || die "mpirun was asked for $np processors, but WRFDA saw $tasks." \
    "This mpirun is not the one WRFDA was compiled with. Correct your PATH, or use -n 1."
fi
if ! grep -q 'WRF-Var completed successfully' "$log" || [ ! -s "$work/wrfvar_output" ]; then
  die "WRFDA did not finish. See $log." \
      "$(cat "$work/rsl.error.0000" "$work/da_wrfvar.log" 2>/dev/null | grep -v '^ *$' | tail -8)"
fi
used=$(sed -n 's/.*Total number of obs\. *= *\([0-9]*\).*/\1/p' "$log" | tail -1)
[ "${used:-0}" -gt 0 ] || die "WRFDA rejected every observation. See $work/qcstat_conv_01."
echo "Used $used values. Difference between observations and model (RMSE):"
awk '/Diagnostics of OI for synop/ {k="Before"} /Diagnostics of AO for synop/ {k="After"}
     k != "" && /RMSE/ {
       if (k == "Before") printf "%-8s%10s%10s%10s%10s%10s\n", "", "U m/s", "V m/s", "T K", "P Pa", "Q g/kg"
       printf "%-8s%10.2f%10.2f%10.2f%10.1f%10.2f\n", k, $3, $4, $5, $6, $7 * 1000; k = "" }' "$work/statistics"

# ---------------------------------------------------------------- 5: boundaries
if [ "$dom" -eq 1 ]; then
  step "5 of 5  Update the boundary file"
  cp -fL "$bdysource" "$work/wrfbdy_d01"
  chmod u+w "$work/wrfbdy_d01"
  cat >"$work/parame.in" <<'NML'
&control_param
 da_file = './wrfvar_output',
 wrf_bdy_file = './wrfbdy_d01',
 wrf_input = './fg',
 domain_id = 1,
 debug = .false.,
 update_lateral_bdy = .true.,
 update_low_bdy = .false.,
 update_lsm = .false.,
 var4d_lbc = .false.,
/
NML
  (cd "$work" && "$wrfda/var/build/da_update_bc.exe") >"$work/update_bc.log" 2>&1 || true
  grep -q 'Update_bc completed successfully' "$work/update_bc.log" ||
    die "The boundary update did not finish. See $work/update_bc.log." "$(tail -5 "$work/update_bc.log")"
  echo "Done."
else
  step "5 of 5  Boundary file: not needed for d0$dom"
fi

# ---------------------------------------------------------------- hand over to wrf.exe
# Copy first, then rename: an interrupted copy never leaves a broken wrfinput
if [ "$source" = "$input" ]; then
  cp -fL "$input" "$input.before_da"
  [ "$dom" -gt 1 ] || cp -fL "$bdy" "$bdy.before_da"
fi
cp -f "$work/wrfvar_output" "$input.new"
files=$input
if [ "$dom" -eq 1 ]; then
  cp -f "$work/wrfbdy_d01" "$bdy.new"
  mv -f "$bdy.new" "$bdy"
  files="$input and $bdy"
fi
mv -f "$input.new" "$input"

printf '\nReady. The observations are now in %s. Next, run wrf.exe.\n' "$files"
echo "The originals end in .before_da. Copy them back to run without observations."
