local keys = {}

local function load_keys()
    local f = io.open("/fluent-bit/etc/keys.txt", "r")
    if not f then
        return
    end
    for raw in f:lines() do
        local line = raw:gsub("%s+", "")
        if line ~= "" and line:sub(1, 1) ~= "#" then
            keys[#keys + 1] = line:lower()
        end
    end
    f:close()
end

load_keys()

local function escape_pat(text)
    return (text:gsub("([%%%(%)%.%+%-%*%?%[%]%^%$])", "%%%1"))
end

local function scrub(text)
    if type(text) ~= "string" then
        return text
    end
    text = text:gsub('[Bb][Ee][Aa][Rr][Ee][Rr]%s+[^%s",}]+', "Bearer [filtered]")
    for _, key in ipairs(keys) do
        local pat = escape_pat(key)
        text = text:gsub('("' .. pat .. '"%s*:%s*")[^"]*"', '%1[filtered]"')
        text = text:gsub("(" .. pat .. '%s*=%s*)[^%s",}]+', "%1[filtered]")
        text = text:gsub("(" .. pat .. '%s*:%s*)[^%s",}]+', "%1[filtered]")
    end
    text = text:gsub("-----BEGIN%s+[A-Z%s]-PRIVATE KEY-----.-+-----END%s+[A-Z%s]-PRIVATE KEY-----", "[filtered-private-key]")
    return text
end

local function field(record, name, fallback)
    local value = record[name]
    if type(value) == "string" and value ~= "" then
        return value
    end
    return fallback
end

local function from_embedded(record)
    local log = record["log"]
    if type(log) ~= "string" then
        return
    end
    local function pull(name)
        local value = log:match('"' .. name .. '"%s*:%s*"([^"]*)"')
        if value and (record[name] == nil or record[name] == "") then
            record[name] = value
        end
    end
    pull("node")
    pull("service")
    pull("instance")
    pull("outcome")
    pull("correlation_id")
    pull("message")
    pull("event")
    pull("account")
    pull("replica")
end

function redact(tag, timestamp, record)
    local raw = record["log"]
    if type(raw) ~= "string" then
        raw = record["message"]
    end
    if type(raw) == "string" and (raw:find("AXIS_COLLECTED", 1, true) or raw:find('"axis_collected"', 1, true)) then
        return -1, timestamp, record
    end

    from_embedded(record)

    for key, value in pairs(record) do
        local lower = string.lower(key)
        for _, secret_key in ipairs(keys) do
            if lower == secret_key or lower:find(secret_key, 1, true) then
                record[key] = "[filtered]"
                value = "[filtered]"
                break
            end
        end
        if type(value) == "string" then
            record[key] = scrub(value)
        end
    end

    local path = record["source_path"] or ""
    local node, service = path:match("/inbox/([^/]+)/([^/]+)%.jsonl$")
    if node and (record["node"] == nil or record["node"] == "") then
        record["node"] = node
    end
    if service and service ~= "watcher-sent" and (record["service"] == nil or record["service"] == "") then
        record["service"] = service
    end
    if tag == "host" and (record["service"] == nil or record["service"] == "") then
        record["service"] = "linux"
    end
    if tag == "docker" and (record["service"] == nil or record["service"] == "") then
        record["service"] = "docker"
        local id = path:match("/([0-9a-f]+)/%1%-json%.log$")
        if id then
            record["instance"] = id:sub(1, 12)
        end
    end
    if tag == "notify" and (record["service"] == nil or record["service"] == "") then
        record["service"] = "alert-watcher"
    end

    record["node"] = field(record, "node", "unknown")
    record["service"] = field(record, "service", "unknown")
    record["instance"] = field(record, "instance", record["replica"] or "unknown")
    record["outcome"] = field(record, "outcome", "unknown")
    record["correlation_id"] = field(record, "correlation_id", "none")
    local message = field(record, "message", field(record, "log", record["service"]))
    record["message"] = scrub(message)
    if record["message"]:find("PRIVATE KEY", 1, true) then
        record["message"] = "[filtered-private-key]"
    end
    record["axis_collected"] = "1"
    record["log"] = nil
    return 1, timestamp, record
end
