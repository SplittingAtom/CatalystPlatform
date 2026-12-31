//! Tell a finished upload from a dropped one.
//!
//! tonic reports a cancelled request stream as a normal end of stream, so a
//! client that disconnects half way looks exactly like one that finished, and
//! its partial data would be committed. The HTTP/2 body still knows: only a
//! client that closed its side sent END_STREAM. [`TrackUploadEnd`] wraps the
//! Flight service, watches the request body and leaves an [`UploadEnd`] in the
//! request extensions for `do_put` to check before it commits.

use std::pin::Pin;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::task::{Context, Poll};

use axum::body::HttpBody;
use axum::http;
use bytes::Bytes;
use tonic::body::Body;
use tonic::codegen::Service;
use tonic::server::NamedService;
use tonic::Status;

/// Whether the client finished sending. False until proven.
#[derive(Debug, Clone, Default)]
pub struct UploadEnd(Arc<AtomicBool>);

impl UploadEnd {
    pub fn is_complete(&self) -> bool {
        self.0.load(Ordering::Acquire)
    }

    pub(crate) fn mark_complete(&self) {
        self.0.store(true, Ordering::Release);
    }
}

struct TrackedBody {
    inner: Body,
    end: UploadEnd,
}

impl HttpBody for TrackedBody {
    type Data = Bytes;
    type Error = Status;

    fn poll_frame(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
    ) -> Poll<Option<Result<http_body::Frame<Bytes>, Status>>> {
        let polled = Pin::new(&mut self.inner).poll_frame(cx);
        // A reset stream also ends in `None`, but is_end_stream() stays false.
        if matches!(polled, Poll::Ready(None | Some(Ok(_)))) && self.inner.is_end_stream() {
            self.end.mark_complete();
        }
        polled
    }

    fn is_end_stream(&self) -> bool {
        self.inner.is_end_stream()
    }

    fn size_hint(&self) -> http_body::SizeHint {
        self.inner.size_hint()
    }
}

/// Service wrapper that adds an [`UploadEnd`] to every request.
#[derive(Clone)]
pub struct TrackUploadEnd<S>(pub S);

impl<S: NamedService> NamedService for TrackUploadEnd<S> {
    const NAME: &'static str = S::NAME;
}

impl<S: Service<http::Request<Body>>> Service<http::Request<Body>> for TrackUploadEnd<S> {
    type Response = S::Response;
    type Error = S::Error;
    type Future = S::Future;

    fn poll_ready(&mut self, cx: &mut Context<'_>) -> Poll<Result<(), S::Error>> {
        self.0.poll_ready(cx)
    }

    fn call(&mut self, request: http::Request<Body>) -> S::Future {
        let (mut parts, inner) = request.into_parts();
        let end = UploadEnd::default();
        parts.extensions.insert(end.clone());
        self.0.call(http::Request::from_parts(
            parts,
            Body::new(TrackedBody { inner, end }),
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::convert::Infallible;
    use std::future::{poll_fn, Future};
    use std::time::Duration;

    use arrow_flight::flight_service_client::FlightServiceClient;
    use arrow_flight::FlightData;
    use tokio::sync::{mpsc, oneshot};

    /// Reads a request body to its end, then reports what `UploadEnd` says.
    #[derive(Clone)]
    struct Probe(mpsc::UnboundedSender<bool>);

    impl NamedService for Probe {
        const NAME: &'static str = "arrow.flight.protocol.FlightService";
    }

    impl Service<http::Request<Body>> for Probe {
        type Response = http::Response<Body>;
        type Error = Infallible;
        type Future = Pin<Box<dyn Future<Output = Result<Self::Response, Infallible>> + Send>>;

        fn poll_ready(&mut self, _: &mut Context<'_>) -> Poll<Result<(), Infallible>> {
            Poll::Ready(Ok(()))
        }

        fn call(&mut self, request: http::Request<Body>) -> Self::Future {
            let report = self.0.clone();
            // A task, because a disconnect drops the response future.
            let read = tokio::spawn(async move {
                let end = request.extensions().get::<UploadEnd>().cloned().unwrap();
                let mut body = request.into_body();
                while let Some(Ok(_)) = poll_fn(|cx| Pin::new(&mut body).poll_frame(cx)).await {}
                report.send(end.is_complete()).unwrap();
            });
            Box::pin(async move {
                let _ = read.await;
                Ok(Status::ok("").into_http())
            })
        }
    }

    async fn server() -> (
        FlightServiceClient<tonic::transport::Channel>,
        mpsc::UnboundedReceiver<bool>,
    ) {
        let (tx, rx) = mpsc::unbounded_channel();
        let port = std::net::TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .port();
        tokio::spawn(
            tonic::transport::Server::builder()
                .add_service(TrackUploadEnd(Probe(tx)))
                .serve(([127, 0, 0, 1], port).into()),
        );
        let url = format!("http://127.0.0.1:{port}");
        for _ in 0..50 {
            let endpoint = tonic::transport::Endpoint::from_shared(url.clone()).unwrap();
            if let Ok(channel) = endpoint.connect().await {
                return (FlightServiceClient::new(channel), rx);
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        panic!("server did not start");
    }

    fn message() -> FlightData {
        FlightData {
            data_body: vec![7u8; 1000].into(),
            ..Default::default()
        }
    }

    #[tokio::test]
    async fn a_finished_upload_is_complete() {
        let (mut client, mut ended) = server().await;
        let _ = client
            .do_put(futures::stream::iter(vec![message(), message()]))
            .await;
        assert!(ended.recv().await.unwrap());
    }

    #[tokio::test]
    async fn a_dropped_upload_is_not_complete() {
        let (mut client, mut ended) = server().await;
        let (sent_tx, sent) = oneshot::channel();
        // Two messages, then silence: the client never finishes.
        let stream = async_stream::stream! {
            yield message();
            yield message();
            let _ = sent_tx.send(());
            std::future::pending::<()>().await;
        };
        let call = tokio::spawn(async move { client.do_put(stream).await.map(|_| ()) });
        sent.await.unwrap();
        tokio::time::sleep(Duration::from_millis(50)).await;
        call.abort();
        let complete = tokio::time::timeout(Duration::from_secs(10), ended.recv()).await;
        assert_eq!(complete.expect("the server never saw the end"), Some(false));
    }
}
