FROM python:3.13-slim
WORKDIR /app
COPY rollout.py diagnostics.py ./
USER 65532:65532
ENTRYPOINT ["python", "-B", "rollout.py"]
CMD ["-"]
