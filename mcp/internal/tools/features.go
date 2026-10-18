package tools

import (
	"context"
	"encoding/json"
	"net/http"
	"net/url"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

type searchFeaturesArgs struct {
	Text string `json:"text"`
}

type nameArgs struct {
	Name string `json:"name"`
}

type buildTrainingSetArgs struct {
	Name            string   `json:"name"`
	SpineSQL        string   `json:"spine_sql"`
	TimestampColumn string   `json:"timestamp_column"`
	Views           []string `json:"views"`
	OutputNamespace string   `json:"output_namespace"`
	OutputTable     string   `json:"output_table"`
}

type getTrainingDatasetArgs struct {
	DatasetID string `json:"dataset_id"`
}

type getEntityFeaturesArgs struct {
	Entity string         `json:"entity"`
	Keys   map[string]any `json:"keys"`
}

// trainingSetBody keeps the Python body's key order.
type trainingSetBody struct {
	Name         string            `json:"name"`
	Spine        trainingSetSpine  `json:"spine"`
	FeatureViews []featureViewRef  `json:"feature_views"`
	Output       trainingSetOutput `json:"output"`
}

type trainingSetSpine struct {
	Type            string `json:"type"`
	SQL             string `json:"sql"`
	TimestampColumn string `json:"timestamp_column"`
}

type featureViewRef struct {
	View string `json:"view"`
}

type trainingSetOutput struct {
	Type      string `json:"type"`
	Namespace string `json:"namespace"`
	Table     string `json:"table"`
}

func registerFeatures(s *mcp.Server, d Deps) {
	add(s, toolSpec{name: "list_entities", description: descListEntities, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, _ noArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/features/entities", Route: "/features/entities"})
		})

	add(s, toolSpec{name: "search_features", description: descSearchFeatures, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in searchFeaturesArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: "/features/search",
				Route: "/features/search", Query: url.Values{"q": {in.Text}}})
		})

	add(s, toolSpec{name: "get_feature_view", description: descGetFeatureView, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in nameArgs) (*mcp.CallToolResult, error) {
			p, err := path("name", "features", "views", in.Name)
			if err != nil {
				return nil, err
			}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: p,
				Route: "/features/views/{name}", Query: url.Values{"include_freshness": {"true"}}})
		})

	add(s, toolSpec{name: "build_training_set", description: descBuildTrainingSet, annotations: additive()},
		limited(d, func(ctx context.Context, req *mcp.CallToolRequest, in buildTrainingSetArgs) (*mcp.CallToolResult, error) {
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: "/features/training-datasets",
				Route: "/features/training-datasets", JSON: trainingSetRequest(in)})
		}))

	add(s, toolSpec{name: "get_training_dataset", description: descGetTrainingDataset, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in getTrainingDatasetArgs) (*mcp.CallToolResult, error) {
			p, err := path("dataset_id", "features", "training-datasets", in.DatasetID)
			if err != nil {
				return nil, err
			}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodGet, Path: p, Route: "/features/training-datasets/{dataset_id}"})
		})

	add(s, toolSpec{name: "get_entity_features", description: descGetEntityFeatures, annotations: readOnly()},
		func(ctx context.Context, req *mcp.CallToolRequest, in getEntityFeaturesArgs) (*mcp.CallToolResult, error) {
			p, err := path("entity", "features", "entities", in.Entity, "context")
			if err != nil {
				return nil, err
			}
			body := map[string]json.RawMessage{"keys": rawObject(req, "keys", emptyObject())}
			return d.Proxy.Call(ctx, req, proxy.Request{Method: http.MethodPost, Path: p,
				Route: "/features/entities/{entity}/context", JSON: body})
		})
}

func trainingSetRequest(in buildTrainingSetArgs) trainingSetBody {
	views := make([]featureViewRef, 0, len(in.Views))
	for _, v := range in.Views {
		views = append(views, featureViewRef{View: v})
	}
	return trainingSetBody{
		Name:         in.Name,
		Spine:        trainingSetSpine{Type: "sql", SQL: in.SpineSQL, TimestampColumn: in.TimestampColumn},
		FeatureViews: views,
		Output:       trainingSetOutput{Type: "iceberg", Namespace: in.OutputNamespace, Table: in.OutputTable},
	}
}
