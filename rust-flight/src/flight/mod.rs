//! Arrow Flight server module.
//!
//! This module implements the Arrow Flight service for streaming query results.

pub mod auth;
pub mod authenticator;
pub mod handlers;
pub mod introspection;
pub mod put;
pub mod server;
pub mod visibility;

pub use server::FlightServer;
