# Bus Booking
    export SECRET_KEY=$(openssl rand -hex 32)
    docker compose up -d --build
Open http://localhost:5000. Register an operator, add a route, then book as a passenger.
- SEED_DEMO=1 (default) adds sample routes with made-up fares and timings. Use SEED_DEMO=0 for real use.
- Payments are simulated. SMS is not included.
- Email invoices need SMTP_HOST, SMTP_USER, SMTP_PASS (port 587).
- Demo over HTTP only; add HTTPS before real use.
