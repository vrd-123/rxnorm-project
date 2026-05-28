#!/bin/bash
# ============================================================
# RxNorm Pipeline — EC2 Bootstrap / User Data Script
# ============================================================
# Run this ONCE on a fresh Amazon Linux 2023 / Ubuntu EC2
# t2.micro instance to install the pipeline and configure the
# monthly cron schedule.
#
# Usage (as EC2 User Data or manual SSH):
#   chmod +x infra/ec2_bootstrap.sh
#   sudo ./infra/ec2_bootstrap.sh
# ============================================================

set -euo pipefail

PIPELINE_DIR="/opt/rxnorm-pipeline"
VENV_DIR="${PIPELINE_DIR}/.venv"
LOG_DIR="/var/log/rxnorm-pipeline"
CRON_USER="rxnorm"

echo "==> [1/7] Installing system dependencies"
if command -v yum &>/dev/null; then
    # Amazon Linux 2023
    yum update -y
    yum install -y python3.11 python3.11-pip git
else
    # Ubuntu / Debian
    apt-get update -y
    apt-get install -y python3.11 python3.11-venv python3-pip git
fi

echo "==> [2/7] Creating dedicated pipeline user"
if ! id -u "${CRON_USER}" &>/dev/null; then
    useradd --system --no-create-home --shell /bin/false "${CRON_USER}"
fi

echo "==> [3/7] Setting up pipeline directory"
mkdir -p "${PIPELINE_DIR}" "${LOG_DIR}"

# Copy project files from the current directory (where the script is executed)
echo "Copying project files to ${PIPELINE_DIR}"
cp -a . "${PIPELINE_DIR}/"

echo "==> [4/7] Creating Python virtual environment"
python3.11 -m venv "${VENV_DIR}"
"${VENV_DIR}/bin/pip" install --upgrade pip
"${VENV_DIR}/bin/pip" install "${PIPELINE_DIR}[dev]" 2>/dev/null || \
"${VENV_DIR}/bin/pip" install "${PIPELINE_DIR}"

echo "==> [5/7] Copying .env file"
# Place your .env file at /opt/rxnorm-pipeline/.env before running this script
# or set environment variables via AWS Systems Manager Parameter Store / Secrets Manager
if [ ! -f "${PIPELINE_DIR}/.env" ]; then
    echo "WARNING: ${PIPELINE_DIR}/.env not found. Pipeline will rely on EC2 IAM role for AWS auth."
fi

echo "==> [6/7] Setting file ownership and permissions"
chown -R "${CRON_USER}:${CRON_USER}" "${PIPELINE_DIR}" "${LOG_DIR}"
chmod 750 "${PIPELINE_DIR}"
chmod 640 "${PIPELINE_DIR}/.env" 2>/dev/null || true

echo "==> [7/7] Installing monthly cron schedule"
# Run the pipeline on the 1st of every month at 06:00 UTC
# (RxNorm full releases are published monthly by NLM, usually around the 1st week)
CRON_LINE="0 6 1 * * ${CRON_USER} cd ${PIPELINE_DIR} && ${VENV_DIR}/bin/python -m rxnorm_pipeline.pipeline >> ${LOG_DIR}/pipeline.log 2>&1"

CRON_FILE="/etc/cron.d/rxnorm-pipeline"
echo "${CRON_LINE}" > "${CRON_FILE}"
chmod 644 "${CRON_FILE}"

echo ""
echo "============================================================"
echo "RxNorm Pipeline bootstrap complete!"
echo ""
echo "Monthly cron schedule set:"
echo "  ${CRON_LINE}"
echo ""
echo "To run the pipeline immediately:"
echo "  sudo -u ${CRON_USER} ${VENV_DIR}/bin/python -m rxnorm_pipeline.pipeline"
echo ""
echo "To check logs:"
echo "  tail -f ${LOG_DIR}/pipeline.log"
echo "============================================================"
