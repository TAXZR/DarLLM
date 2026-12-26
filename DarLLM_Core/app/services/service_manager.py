class ServiceManager:
    """Starts and health-checks local provider services without exposing terminals."""

    def __init__(self) -> None:
        self.services = {}

    def register(self, service_id: str, service) -> None:
        self.services[service_id] = service

    def start_all_required(self) -> None:
        """Start owned local services without making Core availability depend on them."""
        for service_id, service in self.services.items():
            ensure = getattr(service, "ensure_server", None)
            if not ensure:
                continue
            try:
                ensure()
            except Exception as exc:
                # A local runtime is optional; Core must remain available so the
                # UI can report runtime health and recover when the runtime returns.
                import logging
                logging.getLogger(__name__).warning(
                    "Optional service '%s' is unavailable during startup: %s", service_id, exc
                )

    def stop_all(self) -> None:
        for service in self.services.values():
            process = getattr(service, "_server_process", None)
            if process and process.poll() is None:
                # Do not kill externally managed services. We only own a
                # process that DarLLM itself started.
                process.terminate()
