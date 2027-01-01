# mpas-utils

git clone git@github.com:huangwei0123/mpas-utils.git
cd mpas-utils
conda env create -f environment.yml
conda activate mpas-utils


## Color the globe by the time each MPI rank takes

`make_rank_profile.py` turns the results of an MPAS profiling run (`perf/001-baseline/job_profile.sh`) into one value per
rank, for StarViewer:

    python make_rank_profile.py RESULTS_DIR -o rank_profile.nc

`python make_rank_profile.py -h` lists the files it needs.
