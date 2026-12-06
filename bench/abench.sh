#!/bin/bash

source config

ab "$@" -H "Authorization: Bearer $TOKEN" "http://$IP:8123/api/history/period?filter_entity_id=sun.sun"


