#!/bin/bash

TOKEN="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiI0ZTUzYWUyNGM2MDI0MzQzOGU0OTljOTMyOWE5NmFmZiIsImlhdCI6MTc5NjMwOTU3NywiZXhwIjoyMTExNjY5NTc3fQ.88Ne8YI8xRHEOYjSZZqJNQA5OGOW9WoBNzLd703JPj0"
IP=192.168.42.162

ab "$@" -H "Authorization: Bearer $TOKEN" "http://$IP:8123/api/history/period?filter_entity_id=sun.sun"


