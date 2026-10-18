// Command conformance-authproxy sits between the MCP conformance CLI (which
// cannot send credentials in server mode) and catalyst-mcp, adding one
// Authorization header to every request. Test tooling only: it is not built
// into the image (scripts/mcp/conformance.sh, CAT-224).
package main

import (
	"flag"
	"log"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"time"
)

func main() {
	listen := flag.String("listen", "127.0.0.1:18820", "address to listen on")
	target := flag.String("target", "http://127.0.0.1:18819", "catalyst-mcp base URL")
	flag.Parse()
	key := os.Getenv("CONFORMANCE_KEY")
	if key == "" {
		log.Fatal("CONFORMANCE_KEY is required")
	}
	upstream, err := url.Parse(*target)
	if err != nil {
		log.Fatalf("-target: %v", err)
	}
	proxy := &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.SetURL(upstream)
			pr.Out.Host = pr.In.Host // keep the client's Host (dns-rebinding scenario)
			pr.Out.Header.Set("Authorization", "Bearer "+key)
		},
		FlushInterval: -1, // stream SSE frames as they arrive
	}
	srv := &http.Server{Addr: *listen, Handler: proxy, ReadHeaderTimeout: 10 * time.Second}
	log.Fatal(srv.ListenAndServe())
}
