# For backup.sh and restore.sh: find this hub's containers by their labels,
# which stay the same when a deploy renames the containers.

# Docker Compose names a project after its folder unless told otherwise.
hub_folder=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && basename "$PWD")
project="${COMPOSE_PROJECT_NAME:-$(printf %s "$hub_folder" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')}"

container() {  # container <service>
    local ids
    ids=$(docker ps -q --filter "label=com.docker.compose.project=$project" \
        --filter "label=com.docker.compose.service=$1")
    if [ "$(printf '%s\n' "$ids" | grep -c .)" -ne 1 ]; then
        echo "Expected one running '$1' container in project '$project'." >&2
        echo "Projects running here:" >&2
        docker ps --format '{{.Label "com.docker.compose.project"}}' | sort -u | sed '/^$/d; s/^/  /' >&2
        echo "Set COMPOSE_PROJECT_NAME to the right one." >&2
        return 1
    fi
    printf '%s' "$ids"
}
