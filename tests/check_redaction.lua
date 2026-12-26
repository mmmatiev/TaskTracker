-- Run from the repository root with Lua 5.4. Use the same keys as Fluent Bit.
local root = "deploy/defense/logs/fluent-bit/"
local env = setmetatable({
    io = {open = function(path, mode)
        assert(path == "/fluent-bit/etc/keys.txt" and mode == "r")
        return assert(io.open(root .. "keys.txt", mode))
    end}
}, {__index = _G})
assert(loadfile(root .. "redact.lua", "t", env))()

for _, message in ipairs({
    "login password=fixture-secret-value token=fixture-token-value",
    "Authorization: Bearer fixture-token-value",
    '{"message":"password=fixture-secret-value token=fixture-token-value","authorization":"Bearer fixture-token-value"}'
}) do
    local code, _, record = env.redact("inbox", 0, {
        message = message,
        authorization = "Bearer fixture-token-value",
        correlation_id = "demo-redact"
    })
    assert(code == 1 and record.correlation_id == "demo-redact")
    assert(record.authorization == "[filtered]")
    assert(record.message:find("[filtered]", 1, true))
    assert(not record.message:find("fixture-", 1, true))
end
print("Lua redaction OK")
