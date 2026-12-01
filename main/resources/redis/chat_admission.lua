-- KEYS share a cluster hash tag. Only hashes, counters and an opaque claim token are stored.
-- KEYS: idempotency, then one key per applicable bucket.
-- ARGV: fingerprint, claim, useIdempotency, claimTtlMs, then capacity/refillMillis pairs.
-- Reply: outcome, retryMillis, limiting bucket index (1-based, without the idempotency key).
if ARGV[3] == '1' then
    local prior = redis.call('HGET', KEYS[1], 'fingerprint')
    if prior then
        if prior == ARGV[1] then return {2, 0, 0} else return {3, 0, 0} end
    end
end
local stamp = redis.call('TIME')
local now = tonumber(stamp[1]) * 1000 + math.floor(tonumber(stamp[2]) / 1000)
local buckets = {}
local retry, scope = 0, 0
for i = 2, #KEYS do
    local capacity = tonumber(ARGV[i * 2 + 1])
    local refill_ms = tonumber(ARGV[i * 2 + 2])
    local row = redis.call('HMGET', KEYS[i], 'tokens', 'at')
    local tokens = tonumber(row[1]) or capacity
    local at = tonumber(row[2]) or now
    tokens = math.min(capacity, tokens + math.max(0, now - at) / refill_ms)
    buckets[i] = {tokens = tokens, at = math.max(now, at), ttl = math.ceil(capacity * refill_ms) + 1000}
    if tokens < 1 then
        local wait = math.ceil((1 - tokens) * refill_ms) + math.max(0, at - now)
        if wait > retry then retry, scope = wait, i - 1 end
    end
end
-- Refused work changes neither quotas nor replay state.
if retry > 0 then return {0, retry, scope} end
for i = 2, #KEYS do
    local bucket = buckets[i]
    redis.call('HSET', KEYS[i], 'tokens', tostring(bucket.tokens - 1), 'at', tostring(bucket.at))
    redis.call('PEXPIRE', KEYS[i], bucket.ttl)
end
if ARGV[3] == '1' then
    redis.call('HSET', KEYS[1], 'fingerprint', ARGV[1], 'claim', ARGV[2])
    redis.call('PEXPIRE', KEYS[1], ARGV[4])
end
return {1, 0, 0}
