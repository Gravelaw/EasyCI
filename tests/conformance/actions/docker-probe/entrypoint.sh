#!/bin/sh
# Writes what the container sees into the workspace; a later step copies it to the observations.
out="$GITHUB_WORKSPACE/.conformance-docker"
mkdir -p "$out"
{
  echo "pwd=$(pwd)"
  echo "args=$*"
  echo "github_workspace=$GITHUB_WORKSPACE"
  echo "github_output=$GITHUB_OUTPUT"
  echo "github_env=$GITHUB_ENV"
  echo "github_path=$GITHUB_PATH"
  echo "github_event_path=$GITHUB_EVENT_PATH"
  echo "home=$HOME"
} > "$out/docker-action.txt"
env | grep -v -i -E 'token|secret|password|key' | sort > "$out/docker-action.env"
grep -E ' /github' /proc/mounts | awk '{print $2}' | sort > "$out/docker-action.mounts"
echo "docker-out=from-container" >> "$GITHUB_OUTPUT"
