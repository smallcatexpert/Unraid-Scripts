FROM python:3.13-slim
RUN --mount=type=secret,id=ca_bundle,target=/etc/ssl/certs/ca-certificates.crt pip install --no-cache-dir PyYAML==6.0.3
COPY --chmod=0444 check_compose.py /opt/check_compose.py
WORKDIR /scan
ENTRYPOINT ["python", "-I", "-B", "/opt/check_compose.py", "--export"]
