#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
python3 -m unittest discover -s tests -p 'test_analytics_service.py' -v
python3 -m unittest discover -s tests -p 'test_api_cli.py' -v
python3 -m unittest discover -s tests -p 'test_live_infra.py' -v
