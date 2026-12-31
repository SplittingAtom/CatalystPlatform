//! The upload descriptor: `{"namespace": "cat.ns", "table": "t", "mode": "append"}`.

use arrow_flight::FlightDescriptor;
use serde::Deserialize;

/// Only appends exist in v1.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PutMode {
    Append,
}

/// Unknown fields are refused, so a client asking for something this server
/// does not do (`evolve_schema`, `key_columns`) hears about it.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PutDescriptor {
    pub namespace: String,
    pub table: String,
    pub mode: PutMode,
}

const MAX_DESCRIPTOR_BYTES: usize = 4096;

/// Names go into a catalog URL, so only plain identifier characters pass.
fn is_plain_name(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 255
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

impl PutDescriptor {
    pub fn parse(descriptor: Option<&FlightDescriptor>) -> Result<Self, String> {
        let cmd = descriptor.map(|d| d.cmd.as_ref()).unwrap_or_default();
        if cmd.is_empty() {
            return Err("DoPut needs a command descriptor: \
                 {\"namespace\": \"catalog.namespace\", \"table\": \"table\", \"mode\": \"append\"}"
                .to_string());
        }
        if cmd.len() > MAX_DESCRIPTOR_BYTES {
            return Err("DoPut descriptor is too long".to_string());
        }
        let parsed: Self =
            serde_json::from_slice(cmd).map_err(|e| format!("Invalid DoPut descriptor: {e}"))?;
        let namespace: Vec<&str> = parsed.namespace.split('.').collect();
        if namespace.len() != 2 || !namespace.iter().all(|p| is_plain_name(p)) {
            return Err(
                "Invalid DoPut descriptor: namespace must be catalog.namespace".to_string(),
            );
        }
        if !is_plain_name(&parsed.table) {
            return Err("Invalid DoPut descriptor: table must be a plain table name".to_string());
        }
        Ok(parsed)
    }

    /// `catalog.namespace.table`.
    pub fn table_id(&self) -> String {
        format!("{}.{}", self.namespace, self.table)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(cmd: &str) -> Result<PutDescriptor, String> {
        PutDescriptor::parse(Some(&FlightDescriptor::new_cmd(cmd.to_string())))
    }

    #[test]
    fn a_valid_descriptor_names_its_table() {
        let d = parse(r#"{"namespace":"sales.eu_raw","table":"orders","mode":"append"}"#).unwrap();
        assert_eq!(d.table_id(), "sales.eu_raw.orders");
    }

    #[test]
    fn unknown_fields_and_modes_are_refused() {
        let e = parse(r#"{"namespace":"a.b","table":"t","mode":"append","evolve_schema":true}"#)
            .unwrap_err();
        assert!(e.contains("evolve_schema"), "{e}");
        assert!(parse(r#"{"namespace":"a.b","table":"t","mode":"upsert"}"#).is_err());
        assert!(parse(r#"{"namespace":"a.b","table":"t"}"#).is_err());
    }

    #[test]
    fn names_that_could_change_the_catalog_url_are_refused() {
        for (ns, t) in [
            ("a", "t"),
            ("a.b.c", "t"),
            ("a.", "t"),
            ("a.b", ""),
            ("a.b", "t/../x"),
            ("a.b", "t?x=1"),
            ("a.b/c", "t"),
            ("a.b", "t%2f"),
            ("a.b", "x.y"),
        ] {
            let cmd = serde_json::json!({"namespace": ns, "table": t, "mode": "append"});
            assert!(parse(&cmd.to_string()).is_err(), "{ns} {t}");
        }
    }

    #[test]
    fn a_path_or_missing_descriptor_is_refused() {
        assert!(PutDescriptor::parse(None).is_err());
        let path = FlightDescriptor::new_path(vec!["a".into(), "b".into(), "t".into()]);
        assert!(PutDescriptor::parse(Some(&path)).is_err());
    }
}
