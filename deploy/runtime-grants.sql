GRANT USAGE ON SCHEMA public TO stockflow_api;

GRANT SELECT ON public.users TO stockflow_api;
GRANT SELECT, INSERT, UPDATE ON public.products TO stockflow_api;
GRANT SELECT, INSERT ON public.stock_movements TO stockflow_api;
GRANT SELECT, INSERT, DELETE ON public.auth_sessions TO stockflow_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.auth_rate_limits TO stockflow_api;
GRANT USAGE ON SEQUENCE public.products_id_seq, public.stock_movements_id_seq TO stockflow_api;
