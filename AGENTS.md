# Repository Guidelines

## Project Structure & Module Organization

The current workspace contains no application source, tests, or assets. For the initial layout, keep application code in `src/`, tests in `tests/`, and shared static files in `assets/` when needed. Follow the chosen framework’s directory conventions where they apply. Keep dependency manifests and setup instructions at the repository root.

## Build, Test, and Development Commands

Build, test, and local run commands are pending selection of the project toolchain. When adding the first runnable code, document the exact commands for installing dependencies, starting the application, running tests, and building a distributable if applicable. Record required runtime versions and verify the instructions from a clean checkout.

## Coding Style & Naming Conventions

Use the indentation and naming conventions of the chosen language and framework. Once formatter or linter configuration is added, run those tools before submitting changes. Name files and modules after their purpose, and keep related code together.

## Testing Guidelines

Choose a test runner supported by the project’s toolchain and document how to run both the full suite and an individual test file. Follow the runner’s file discovery conventions and give tests names that describe expected behavior. Cover the main behavior and relevant failure cases. Add regression tests for reproducible bugs. A coverage threshold has yet to be established.

## Commit & Pull Request Guidelines

Git history is unavailable in this workspace. Use short, imperative commit subjects such as `Add initial configuration loader`. In pull requests, summarize the change and its purpose, list the checks you ran, and link related issues when available. Include screenshots for visible interface changes and call out any setup steps reviewers will need.
