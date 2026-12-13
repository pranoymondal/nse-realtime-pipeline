FROM python:3.12-slim
RUN pip install --no-cache-dir "dbt>=2.0,<3.0" \
 && useradd --create-home app \
 && mkdir /dbt && chown app:app /dbt          # dbt writes target/ and logs/ here
WORKDIR /dbt
COPY --chown=app:app . .
USER app
CMD ["python", "-u", "run_dbt.py"]