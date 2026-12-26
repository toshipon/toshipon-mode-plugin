# Security Guidelines

## Security Checks

Before every commit:
- [ ] No hardcoded secrets (API keys, passwords, tokens)
- [ ] All user inputs validated
- [ ] SQL injection prevention (parameterized queries)
- [ ] XSS prevention (sanitized HTML)
- [ ] CSRF protection enabled
- [ ] Authentication/authorization verified
- [ ] Rate limiting on all endpoints
- [ ] Error messages don't leak sensitive data

## Secret Management

- Do not hardcode secrets in source code; use environment variables or a secret manager
- Validate that required secrets are present at startup
- Rotate any secrets that may have been exposed

## Security Response Protocol

If you find a security issue:
1. Stop the current work
2. Use **security-reviewer** agent
3. Fix critical issues before continuing
4. Rotate any exposed secrets
5. Review entire codebase for similar issues
