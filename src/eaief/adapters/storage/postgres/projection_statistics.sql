-- Run once as the projection owner in the intended schema. Grant EXECUTE separately.
DO $install$
DECLARE
    target name := pg_catalog.current_schema();
    routine text := pg_catalog.format('%I.eaief_refresh_index_statistics()', target);
    body text := pg_catalog.format(
        'BEGIN ANALYZE %1$I.index_segments, %1$I.index_postings, %1$I.index_positions; END;',
        target
    );
BEGIN
    IF (SELECT count(*) FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = target AND c.relname IN ('index_segments', 'index_postings', 'index_positions')
          AND c.relkind = 'r' AND pg_catalog.pg_has_role(current_user, c.relowner, 'USAGE')) <> 3 THEN
        RAISE EXCEPTION 'Run as the owner of the three projection tables in the intended schema';
    END IF;
    EXECUTE pg_catalog.format(
        'CREATE OR REPLACE FUNCTION %s RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS %L',
        routine, body
    );
    EXECUTE pg_catalog.format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', routine);
END
$install$;
