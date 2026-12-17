# Optional local Apache Airflow container for Blueprint Studio.
# Only needed if you opt into local Docker Airflow (./setup_ubuntu.sh --install-airflow-docker).
FROM apache/airflow:2.10.5-python3.12

RUN pip install --no-cache-dir \
    "duckdb>=1.0.0" "pandas>=2.0.0" "python-pptx>=1.0.0" "python-docx>=1.1.0" \
    "openpyxl>=3.1.0" "matplotlib>=3.8.0" "Pillow>=10.0.0" "pypdfium2>=4.30.0" \
    "cairosvg>=2.7.0" "PyYAML>=6.0.0" "requests>=2.31.0" "beautifulsoup4>=4.12.0" \
    "fonttools>=4.40.0" "zstandard>=0.22.0"
