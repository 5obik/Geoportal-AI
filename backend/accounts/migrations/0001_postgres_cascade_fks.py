from django.db import migrations

FK_RULES = (
    # (table_name, column_name, ref_table, ref_column, delete_action)
    ("gis_user_area", "owner_id", "auth_user", "id", "CASCADE"),
    ("gis_analysis_selection", "owner_id", "auth_user", "id", "CASCADE"),
    ("gis_analysis_selection", "area_id", "gis_user_area", "id", "CASCADE"),
    ("gis_selection_building", "selection_id", "gis_analysis_selection", "id", "CASCADE"),
    ("chat_conversation", "owner_id", "auth_user", "id", "CASCADE"),
    ("chat_conversation", "area_id", "gis_user_area", "id", "SET NULL"),
    ("chat_message", "conversation_id", "chat_conversation", "id", "CASCADE"),
    ("chat_message", "selection_id", "gis_analysis_selection", "id", "SET NULL"),
    ("chat_tool_execution_log", "owner_id", "auth_user", "id", "CASCADE"),
    ("chat_tool_execution_log", "conversation_id", "chat_conversation", "id", "SET NULL"),
    ("auth_user_groups", "user_id", "auth_user", "id", "CASCADE"),
    ("auth_user_user_permissions", "user_id", "auth_user", "id", "CASCADE"),
    ("django_admin_log", "user_id", "auth_user", "id", "CASCADE"),
)


def _apply_fk_rules(schema_editor, *, reverse: bool) -> None:
    if schema_editor.connection.vendor != "postgresql":
        return

    with schema_editor.connection.cursor() as cursor:
        for table_name, col_name, ref_table, ref_col, action in FK_RULES:
            cursor.execute(
                """
                SELECT c.conname
                FROM pg_constraint c
                JOIN pg_attribute a
                  ON a.attrelid = c.conrelid
                 AND a.attnum = ANY(c.conkey)
                WHERE c.contype = 'f'
                  AND c.conrelid = %s::regclass
                  AND c.confrelid = %s::regclass
                  AND a.attname = %s
                """,
                [table_name, ref_table, col_name],
            )
            existing = [row[0] for row in cursor.fetchall()]
            if not existing:
                continue
            target_action = "NO ACTION" if reverse else action
            for conname in existing:
                qn_table = schema_editor.quote_name(table_name)
                qn_con = schema_editor.quote_name(conname)
                qn_col = schema_editor.quote_name(col_name)
                qn_ref = schema_editor.quote_name(ref_table)
                qn_ref_col = schema_editor.quote_name(ref_col)
                cursor.execute(f"ALTER TABLE {qn_table} DROP CONSTRAINT {qn_con}")
                cursor.execute(
                    f"ALTER TABLE {qn_table} ADD CONSTRAINT {qn_con} "
                    f"FOREIGN KEY ({qn_col}) REFERENCES {qn_ref} ({qn_ref_col}) "
                    f"ON DELETE {target_action} DEFERRABLE INITIALLY DEFERRED"
                )


def forwards(apps, schema_editor) -> None:
    _apply_fk_rules(schema_editor, reverse=False)


def backwards(apps, schema_editor) -> None:
    _apply_fk_rules(schema_editor, reverse=True)


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("admin", "0003_logentry_add_action_flag_choices"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("chat", "0001_initial"),
        ("geodata", "0005_addresspoint"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
