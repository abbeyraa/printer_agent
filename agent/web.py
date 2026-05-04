from flask import Flask, render_template

import agent.config as cfg
import agent.state as st


def register_web_routes(app: Flask) -> None:
    @app.get("/")
    def dashboard():
        return render_template(
            "dashboard.html",
            max_copies=cfg.MAX_COPIES,
            printer_name=st.printer_display_name(),
        )
