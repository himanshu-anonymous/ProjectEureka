param(
    [string]$Repository = "himanshu-anonymous/ProjectEureka"
)

$ErrorActionPreference = "Stop"

gh auth status --hostname github.com | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Authenticate with GitHub CLI before applying repository rulesets."
}

$repositoryInfo = gh repo view $Repository --json viewerPermission | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $repositoryInfo.viewerPermission -ne "ADMIN") {
    throw "Repository administrator permission is required to apply rulesets."
}

$rulesetsEndpoint = "repos/$Repository/rulesets"
$existingRulesets = gh api $rulesetsEndpoint | Out-String | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) {
    throw "Unable to read existing repository rulesets."
}

$definitions = @(
    @{
        name = "Main branch protection"
        target = "branch"
        enforcement = "active"
        conditions = @{
            ref_name = @{
                include = @("refs/heads/main")
                exclude = @()
            }
        }
        rules = @(
            @{ type = "deletion" },
            @{ type = "non_fast_forward" },
            @{
                type = "pull_request"
                parameters = @{
                    required_approving_review_count = 1
                    dismiss_stale_reviews_on_push = $true
                    require_code_owner_review = $false
                    require_last_push_approval = $false
                    required_review_thread_resolution = $false
                    allowed_merge_methods = @("squash", "rebase")
                }
            },
            @{
                type = "required_status_checks"
                parameters = @{
                    strict_required_status_checks_policy = $true
                    do_not_enforce_on_create = $false
                    required_status_checks = @(
                        @{ context = "backend-ci" },
                        @{ context = "frontend-mcc-ci" },
                        @{ context = "hygiene-and-secrets" }
                    )
                }
            },
            @{ type = "required_linear_history" }
        )
    },
    @{
        name = "Staging branch protection"
        target = "branch"
        enforcement = "active"
        conditions = @{
            ref_name = @{
                include = @("refs/heads/staging")
                exclude = @()
            }
        }
        rules = @(
            @{ type = "deletion" },
            @{ type = "non_fast_forward" },
            @{
                type = "required_status_checks"
                parameters = @{
                    strict_required_status_checks_policy = $true
                    do_not_enforce_on_create = $false
                    required_status_checks = @(
                        @{ context = "backend-ci" }
                    )
                }
            }
        )
    }
)

foreach ($definition in $definitions) {
    $match = $null
    foreach ($candidate in $existingRulesets) {
        if ($candidate.name -eq $definition.name) {
            $match = $candidate
            break
        }
    }
    $payloadPath = [System.IO.Path]::GetTempFileName()
    try {
        $json = $definition | ConvertTo-Json -Depth 20
        [System.IO.File]::WriteAllText(
            $payloadPath,
            $json,
            (New-Object System.Text.UTF8Encoding($false))
        )
        if ($match) {
            $existingDetails = gh api "$rulesetsEndpoint/$($match.id)" | Out-String | ConvertFrom-Json
            $expectedBranch = [string]@($definition.conditions.ref_name.include)[0]
            $existingBranches = @($existingDetails.conditions.ref_name.include | ForEach-Object { [string]$_ })
            if ($LASTEXITCODE -ne 0 -or $existingDetails.source_type -ne "Repository" -or $existingDetails.target -ne $definition.target -or $existingBranches -notcontains $expectedBranch) {
                throw "Refusing to overwrite an unrelated ruleset named '$($definition.name)'."
            }
            $endpoint = "$rulesetsEndpoint/$($match.id)"
            $method = "PUT"
        }
        else {
            $endpoint = $rulesetsEndpoint
            $method = "POST"
        }

        gh api --method $method $endpoint --input $payloadPath | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to apply ruleset '$($definition.name)'."
        }
    }
    finally {
        Remove-Item -LiteralPath $payloadPath -Force -ErrorAction SilentlyContinue
    }
}

$verifiedRulesets = gh api $rulesetsEndpoint | Out-String | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) {
    throw "Unable to verify repository rulesets after applying them."
}

foreach ($definition in $definitions) {
    $summary = $null
    foreach ($candidate in $verifiedRulesets) {
        if ($candidate.name -eq $definition.name) {
            $summary = $candidate
            break
        }
    }
    if (-not $summary) {
        throw "Ruleset '$($definition.name)' is missing after application."
    }
    $actual = gh api "$rulesetsEndpoint/$($summary.id)" | Out-String | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to read ruleset '$($definition.name)' for verification."
    }

    $expectedBranch = [string]@($definition.conditions.ref_name.include)[0]
    $actualBranches = @($actual.conditions.ref_name.include | ForEach-Object { [string]$_ })
    $branchMatches = $actualBranches -contains $expectedBranch
    if ((-not $actual) -or $actual.enforcement -ne "active" -or $actual.target -ne "branch" -or -not $branchMatches) {
        throw "Ruleset '$($definition.name)' was not verified as active."
    }

    $actualTypes = @($actual.rules | ForEach-Object { $_.type })
    foreach ($rule in $definition.rules) {
        if ($actualTypes -notcontains $rule.type) {
            throw "Ruleset '$($definition.name)' is missing required rule '$($rule.type)'."
        }
    }

    $actualContexts = @(
        $actual.rules |
            Where-Object { $_.type -eq "required_status_checks" } |
            ForEach-Object { $_.parameters.required_status_checks } |
            ForEach-Object { $_.context }
    )
    foreach ($rule in $definition.rules | Where-Object { $_.type -eq "required_status_checks" }) {
        $actualChecks = $actual.rules | Where-Object { $_.type -eq "required_status_checks" } | Select-Object -First 1
        if ($actualChecks.parameters.strict_required_status_checks_policy -ne $true) {
            throw "Ruleset '$($definition.name)' does not require branches to be up to date."
        }
        foreach ($check in $rule.parameters.required_status_checks) {
            if ($actualContexts -notcontains $check.context) {
                throw "Ruleset '$($definition.name)' is missing required check '$($check.context)'."
            }
        }
    }

    $pullRequestRule = $actual.rules | Where-Object { $_.type -eq "pull_request" } | Select-Object -First 1
    if ($pullRequestRule) {
        if ($pullRequestRule.parameters.required_approving_review_count -lt 1 -or $pullRequestRule.parameters.dismiss_stale_reviews_on_push -ne $true) {
            throw "Main branch pull request review requirements were not verified."
        }
        $allowedMergeMethods = @($pullRequestRule.parameters.allowed_merge_methods)
        if ($allowedMergeMethods.Count -ne 2 -or $allowedMergeMethods -notcontains "squash" -or $allowedMergeMethods -notcontains "rebase" -or $allowedMergeMethods -contains "merge") {
            throw "Main branch merge methods were not restricted to squash and rebase."
        }
    }

    Write-Host "Verified active ruleset '$($definition.name)' (id $($actual.id))."
}
