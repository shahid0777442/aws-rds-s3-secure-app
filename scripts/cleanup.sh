#!/usr/bin/env bash
# Usage: BUCKET=<bucket> ./scripts/cleanup.sh   (run with admin credentials, NOT on the app instance)
set -euo pipefail
: "${BUCKET:?set BUCKET}"
aws s3 rm "s3://$BUCKET" --recursive
for kind in Versions DeleteMarkers; do
  ids=$(aws s3api list-object-versions --bucket "$BUCKET" --query "{Objects: $kind[].{Key:Key,VersionId:VersionId}}" --output json)
  if [ "$ids" != '{"Objects":null}' ] && [ "$ids" != '{ "Objects": null }' ]; then
    aws s3api delete-objects --bucket "$BUCKET" --delete "$ids" >/dev/null || true
  fi
done
aws s3api delete-bucket --bucket "$BUCKET"
aws rds delete-db-instance --db-instance-identifier lab-rds --skip-final-snapshot --delete-automated-backups
aws ssm delete-parameters --names /labapp/db_host /labapp/db_user /labapp/db_name /labapp/db_password /labapp/bucket
echo "Done. Now delete in console: DB subnet group, rds-sg, EC2, app-sg, IAM role/profile/policy, subnets, VPC, key pair."
