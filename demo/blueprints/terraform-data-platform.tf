# Synthetic blueprint of a data processing platform.
resource "aws_db_instance" "warehouse" {
  engine         = "postgres"
  instance_class = "db.r6g.large"
  multi_az       = false
}

resource "aws_s3_bucket" "raw_events" {
  bucket = "example-raw-events"
}

resource "aws_ecs_service" "ingest_worker" {
  name          = "ingest-worker"
  desired_count = 2
  depends_on    = [aws_s3_bucket.raw_events]
}

resource "aws_ecs_service" "transform_job" {
  name          = "transform-job"
  desired_count = 1
  depends_on    = [aws_db_instance.warehouse, aws_ecs_service.ingest_worker]
}
