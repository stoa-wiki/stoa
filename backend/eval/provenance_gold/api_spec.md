Retrieval Service API Specification

The service exposes a single POST endpoint at /v2/search that accepts a JSON body. Each request must include a bearer token in the Authorization header. The default page size is 20 results and the maximum allowed is 100.

Rate limiting is enforced per token at 600 requests per minute. When the limit is exceeded the service returns HTTP 429 with a Retry-After header. Responses are cached for 60 seconds at the edge unless a no-store directive is present.
