package com.example.lms.gptsearch.web;

import com.example.lms.gptsearch.web.dto.WebSearchQuery;
import com.example.lms.gptsearch.web.dto.WebSearchResult;



/**
 * A provider of structured web search results. Implementations may apply
 * their own request and response limits. Unavailable credentials or a failed
 * request should yield an empty result so the retrieval chain can continue.
 */
public interface WebSearchProvider {

    /**
     * Execute a web search based on the given query parameters.  Providers
     * may truncate or expand the query as required by their API contracts.
     *
     * @param query The query descriptor including the search string, result
     *              count and freshness preferences
     * @return A list of search result items; never {@code null}
     */
    WebSearchResult search(WebSearchQuery query);

    /**
     * Identify this provider.  Used for logging and configuration.
     *
     * @return The provider identifier
     */
    ProviderId id();
}
