"""Phase 1 ingestion: fetch LIS and LegiScan files, check them against contracts, write bronze.

The flow for every file is the same, and each step lives in its own module:

    sources.py     where a file lives (the only place a URL is written)
    fetch.py       download it politely, archive every distinct version, parse the CSV
    legiscan.py    the same for LegiScan's JSON datasets
    validate.py    check it against a frozen contract; only valid files reach data/raw/validated/
    to_parquet.py  write it as typed "bronze" Parquet with provenance columns
    run.py         the command line that strings the steps together
"""
