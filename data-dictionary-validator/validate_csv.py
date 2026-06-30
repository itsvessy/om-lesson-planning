#!/usr/bin/env python3
import csv
import sys
from collections import defaultdict
from pathlib import Path


RULE_COLUMNS = [
    "field",
    "label",
    "required",
    "unique",
    "case_sensitive",
    "trim_for_duplicates",
]

OPTIONAL_RULE_COLUMNS = [
    "allowed_values",
]

ERROR_COLUMNS = [
    "row_number",
    "field",
    "label",
    "value",
    "error_type",
    "message",
]

TRUE_VALUES = {"true", "yes", "y", "1"}
FALSE_VALUES = {"false", "no", "n", "0", ""}


class ValidationSetupError(Exception):
    pass


def parse_bool(value, field_name, rule_field):
    normalized = value.strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ValidationSetupError(
        "Invalid boolean value for rule field "
        f"'{rule_field}' on '{field_name}': '{value}'"
    )


def parse_allowed_values(value):
    if value == "":
        return []
    return value.split("|")


def read_rules(path):
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise ValidationSetupError("Rules CSV is empty.")

            missing_columns = [
                column for column in RULE_COLUMNS if column not in reader.fieldnames
            ]
            if missing_columns:
                raise ValidationSetupError(
                    "Rules CSV is missing required columns: "
                    + ", ".join(missing_columns)
                )

            rule_data_columns = RULE_COLUMNS + OPTIONAL_RULE_COLUMNS
            rules = []
            seen_fields = set()
            for row_number, row in enumerate(reader, start=2):
                if all((row.get(column) or "") == "" for column in rule_data_columns):
                    continue

                field = row.get("field", "")
                label = row.get("label", "") or field
                if field == "":
                    raise ValidationSetupError(
                        f"Rules CSV row {row_number} has an empty field value."
                    )
                if field in seen_fields:
                    raise ValidationSetupError(
                        f"Rules CSV contains duplicate field rule: '{field}'"
                    )
                seen_fields.add(field)

                rules.append(
                    {
                        "field": field,
                        "label": label,
                        "required": parse_bool(row.get("required", ""), field, "required"),
                        "unique": parse_bool(row.get("unique", ""), field, "unique"),
                        "case_sensitive": parse_bool(
                            row.get("case_sensitive", ""), field, "case_sensitive"
                        ),
                        "trim_for_duplicates": parse_bool(
                            row.get("trim_for_duplicates", ""),
                            field,
                            "trim_for_duplicates",
                        ),
                        "allowed_values": parse_allowed_values(
                            row.get("allowed_values", "")
                        ),
                    }
                )

            if not rules:
                raise ValidationSetupError("Rules CSV does not contain any rules.")
            return rules
    except OSError as error:
        raise ValidationSetupError(f"Could not read rules CSV: {error}") from error
    except csv.Error as error:
        raise ValidationSetupError(f"Could not parse rules CSV: {error}") from error


def read_input_rows(path, rules):
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise ValidationSetupError("Input CSV is empty.")

            duplicate_headers = sorted(find_duplicates(reader.fieldnames))
            if duplicate_headers:
                raise ValidationSetupError(
                    "Input CSV contains duplicate headers: "
                    + ", ".join(duplicate_headers)
                )

            missing_headers = [
                rule["field"] for rule in rules if rule["field"] not in reader.fieldnames
            ]
            if missing_headers:
                raise ValidationSetupError(
                    "Input CSV is missing required headers: "
                    + ", ".join(missing_headers)
                )

            rows = []
            for row_number, row in enumerate(reader, start=2):
                if is_completely_blank_row(row):
                    continue
                rows.append({"row_number": row_number, "data": row})
            return rows
    except OSError as error:
        raise ValidationSetupError(f"Could not read input CSV: {error}") from error
    except csv.Error as error:
        raise ValidationSetupError(f"Could not parse input CSV: {error}") from error


def find_duplicates(values):
    seen = set()
    duplicates = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        else:
            seen.add(value)
    return duplicates


def is_completely_blank_row(row):
    return all((value or "") == "" for value in row.values())


def duplicate_key(value, rule):
    key = value
    if rule["trim_for_duplicates"]:
        key = key.strip()
    if not rule["case_sensitive"]:
        key = key.lower()
    return key


def validate(rows, rules):
    errors = []

    for rule in rules:
        field = rule["field"]
        label = rule["label"]

        if rule["required"]:
            for row in rows:
                value = row["data"].get(field, "")
                if value == "":
                    errors.append(
                        {
                            "row_number": row["row_number"],
                            "field": field,
                            "label": label,
                            "value": value,
                            "error_type": "missing_required",
                            "message": f"{label} is required.",
                        }
                    )

        if rule["allowed_values"]:
            allowed_text = "; ".join(rule["allowed_values"])
            for row in rows:
                value = row["data"].get(field, "")
                if value != "" and value not in rule["allowed_values"]:
                    errors.append(
                        {
                            "row_number": row["row_number"],
                            "field": field,
                            "label": label,
                            "value": value,
                            "error_type": "invalid_value",
                            "message": f"{label} must be one of: {allowed_text}.",
                        }
                    )

        if rule["unique"]:
            rows_by_key = defaultdict(list)
            for row in rows:
                value = row["data"].get(field, "")
                if value == "":
                    continue
                rows_by_key[duplicate_key(value, rule)].append(row)

            for grouped_rows in rows_by_key.values():
                if len(grouped_rows) <= 1:
                    continue
                duplicate_value = grouped_rows[0]["data"].get(field, "")
                duplicate_rows = ", ".join(
                    str(grouped_row["row_number"]) for grouped_row in grouped_rows
                )
                for row in grouped_rows:
                    value = row["data"].get(field, "")
                    errors.append(
                        {
                            "row_number": row["row_number"],
                            "field": field,
                            "label": label,
                            "value": value,
                            "error_type": "duplicate",
                            "message": (
                                f"{label} value '{duplicate_value}' is duplicated "
                                f"on rows {duplicate_rows}."
                            ),
                        }
                    )

    return errors


def write_errors(path, errors):
    try:
        with open(path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=ERROR_COLUMNS)
            writer.writeheader()
            if errors:
                writer.writerows(errors)
            else:
                writer.writerow(
                    {
                        "row_number": "",
                        "field": "",
                        "label": "",
                        "value": "",
                        "error_type": "summary",
                        "message": "No validation errors found.",
                    }
                )
    except OSError as error:
        raise ValidationSetupError(f"Could not write error CSV: {error}") from error


def main(argv):
    if len(argv) != 4:
        script_name = Path(argv[0]).name
        print(
            f"Usage: python3 {script_name} input.csv rules.csv errors.csv",
            file=sys.stderr,
        )
        return 1

    input_path = argv[1]
    rules_path = argv[2]
    output_path = argv[3]

    try:
        rules = read_rules(rules_path)
        rows = read_input_rows(input_path, rules)
        errors = validate(rows, rules)
        write_errors(output_path, errors)
    except ValidationSetupError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    if errors:
        print(f"Validation completed with {len(errors)} error(s).")
        print(f"Error report written to {output_path}")
    else:
        print("Validation completed with 0 errors.")
        print(f"Summary report written to {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
