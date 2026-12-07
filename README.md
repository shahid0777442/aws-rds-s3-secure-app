# AWS RDS + S3 + IAM Role: Secure Lab App

A small Flask application deployed on EC2 that stores records in a **private Amazon RDS (MySQL)** database and files in a **private Amazon S3 bucket**. The app reads its configuration from **SSM Parameter Store** and accesses AWS with the **EC2 instance role** (no access keys in code or on the server).

> No credentials, passwords or access keys are stored in this repository. Use synthetic test data only.

## Architecture

![Architecture](docs/architecture.png)

| Path | Description |
|---|---|
| User -> EC2 | Browser calls Flask on port 5000 |
| EC2 -> RDS | TCP 3306 over private IPs. `rds-sg` allows 3306 **only from `app-sg`** |
| EC2 -> S3 / SSM | boto3 default credential chain, using the instance role `LabAppRole` |

## Repository layout

```
app.py                  Flask app (CRUD + S3 upload/list/download + /health)
static/index.html       Simple web UI
requirements.txt
deploy/labapp.service   systemd unit (gunicorn)
deploy/schema.sql       records table
iam/LabAppPolicy.json   Least-privilege policy (placeholders)
iam/trust.json          EC2 trust policy
scripts/cleanup.sh      Delete bucket, RDS, SSM parameters
docs/                   Screenshots and full report (docx)
```

## Prerequisites

- AWS account, region `us-east-1` (change if needed)
- VPC with 2 public and 2 private subnets in two Availability Zones
- EC2 instance (Ubuntu 24.04, t3.micro) in a public subnet
- AWS CLI access with an admin user for setup (do not run `aws configure` on the app server)

## Setup

### 1. Network and security groups

- Private subnets `10.0.11.0/24` (us-east-1a) and `10.0.12.0/24` (us-east-1b), public subnets `10.0.13.0/24` and `10.0.14.0/24`.
- `app-sg`: allow SSH (22) and app port (5000) **from your own IP only**.
- `rds-sg`: allow MySQL/Aurora (3306) with **source = `app-sg`** (select the security group, not a CIDR).

### 2. RDS

- Create a DB subnet group with `private-a` and `private-b`.
- Create the DB: MySQL, `db.t4g.micro` (or instructor approved), 20 GB gp3, storage autoscaling off, Multi-AZ off, **Public access: No**, security group `rds-sg`, initial database `labdb`, backup retention 1 day.
- Create the table from the EC2 instance:

```bash
sudo apt install -y mariadb-client
mysql -h <RDS_ENDPOINT> -u admin -p labdb < deploy/schema.sql
```

### 3. S3 bucket

```bash
BUCKET=lab-files-<yourname>-$(openssl rand -hex 4)
aws s3api create-bucket --bucket "$BUCKET" --region us-east-1
aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket "$BUCKET" \
  --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
```

### 4. Configuration in SSM Parameter Store (names only, set the values yourself)

```
/labapp/db_host        (String)
/labapp/db_user        (String)
/labapp/db_name        (String)
/labapp/db_password    (SecureString)
/labapp/bucket         (String)
```

```bash
aws ssm put-parameter --name /labapp/db_host --type String --value "<RDS_ENDPOINT>"
read -s -p "DB password: " P; echo
aws ssm put-parameter --name /labapp/db_password --type SecureString --value "$P"; unset P
```

### 5. IAM role (least privilege)

Edit `iam/LabAppPolicy.json` and replace `BUCKET_NAME` and `ACCOUNT_ID`, then:

```bash
aws iam create-policy --policy-name LabAppPolicy --policy-document file://iam/LabAppPolicy.json
aws iam create-role --role-name LabAppRole --assume-role-policy-document file://iam/trust.json
aws iam attach-role-policy --role-name LabAppRole --policy-arn arn:aws:iam::<ACCOUNT_ID>:policy/LabAppPolicy
aws iam create-instance-profile --instance-profile-name LabAppProfile
aws iam add-role-to-instance-profile --instance-profile-name LabAppProfile --role-name LabAppRole
aws ec2 associate-iam-instance-profile --instance-id <INSTANCE_ID> --iam-instance-profile Name=LabAppProfile
```

On the instance verify the role (must show `assumed-role/LabAppRole`):

```bash
aws sts get-caller-identity
```

### 6. Run the app

```bash
cd ~/app
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
sudo cp deploy/labapp.service /etc/systemd/system/labapp.service
sudo systemctl daemon-reload && sudo systemctl enable --now labapp
sudo systemctl status labapp
```

Open `http://<EC2_PUBLIC_IP>:5000`.

## API

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Database and storage status |
| POST | `/records` | Create record |
| GET | `/records`, `/records/<id>` | Read |
| PUT | `/records/<id>` | Update |
| DELETE | `/records/<id>` | Delete |
| POST | `/files` | Upload to `uploads/` |
| GET | `/files` | List files |
| GET | `/files/<name>` | Download |

## Test cases

### Allowed (CRUD and S3)

```bash
curl -X POST localhost:5000/records -H "Content-Type: application/json" \
  -d '{"name":"Test User","email":"test@example.com","note":"synthetic"}'   # {"id":N}
curl localhost:5000/records
curl -X PUT localhost:5000/records/N -H "Content-Type: application/json" \
  -d '{"name":"Updated","email":"test@example.com","note":"edited"}'        # {"updated":1}
curl -X DELETE localhost:5000/records/N                                     # {"deleted":1}

echo "hello synthetic data" > test.txt
curl -F "file=@test.txt" localhost:5000/files    # {"uploaded":"uploads/test.txt"}
curl localhost:5000/files                         # ["uploads/test.txt"]
curl -O localhost:5000/files/test.txt
```

Results observed: create returned `{"id":3}`, update `{"updated":1}`, delete `{"deleted":1}`; the file was uploaded, listed and downloaded, and appeared in the bucket under `uploads/`.

### Denied access (security tests)

| # | Test | Expected | Why |
|---|---|---|---|
| 1 | `mysql -h <RDS_ENDPOINT> -u admin -p` from a laptop | Timeout | RDS is private and `rds-sg` only allows `app-sg` |
| 2 | Open `https://<BUCKET>.s3.amazonaws.com/uploads/test.txt` in a browser | AccessDenied (403) | Block Public Access on, object private |
| 3 | On EC2 with the role: `aws s3 ls` | AccessDenied | No `s3:ListAllMyBuckets` |
| 4 | On EC2: `aws s3 cp test.txt s3://<BUCKET>/other/test.txt` | AccessDenied | Policy allows only `uploads/*` |
| 5 | On EC2: `aws s3 rm s3://<BUCKET>/uploads/test.txt` | AccessDenied | No `s3:DeleteObject` |

Tests 3 to 5 must be run with the instance role (not with an admin or root user).

## Backup, versioning and retention

- **S3 versioning** enabled (recover from accidental overwrite/delete). Add a lifecycle rule to delete non-current versions after 7 days to limit storage cost.
- **S3 encryption**: SSE-S3 (AES-256).
- **RDS automated backups**: 1-day retention for the test window. With point-in-time recovery, RPO is about 5 minutes; RTO is the time to restore a new instance (typically 10 to 30 minutes).
- **Retention**: synthetic data only; everything is deleted after the assessment.
- **Cost**: RDS instance hours/storage, backups, S3 storage/requests, data transfer.

## Screenshots

| | |
|---|---|
| Web UI | ![UI](docs/screenshots/01-web-ui.png) |
| RDS summary | ![RDS](docs/screenshots/02-rds-summary.png) |
| EC2 instance | ![EC2](docs/screenshots/03-ec2-instance.png) |
| VPC | ![VPC](docs/screenshots/04-vpc.png) |
| Subnet private-a | ![private-a](docs/screenshots/05-subnet-private-a.png) |
| Subnet private-b | ![private-b](docs/screenshots/06-subnet-private-b.png) |
| Subnet public-a | ![public-a](docs/screenshots/07-subnet-public-a.png) |
| Subnet public-b | ![public-b](docs/screenshots/08-subnet-public-b.png) |
| rds-sg (3306 from app-sg) | ![rds-sg](docs/screenshots/09-rds-sg.png) |
| app-sg | ![app-sg](docs/screenshots/10-app-sg.png) |

> TODO before submission: add screenshots of `aws sts get-caller-identity` (assumed-role), the RDS "Publicly accessible: No" setting, the DB subnet group, and the denied tests. Also restrict `app-sg` SSH to your IP and replace screenshot 10.

The full report is in [`docs/AWS_RDS_S3_IAM_Report.docx`](docs/AWS_RDS_S3_IAM_Report.docx).

## Cleanup

```bash
BUCKET=<bucket> ./scripts/cleanup.sh      # run with admin credentials, not on the app instance
```

Then delete in the console: DB subnet group, `rds-sg`, EC2 instance and `app-sg`, IAM instance profile/role/policy, subnets and VPC, key pair. Check RDS > Snapshots for leftovers. Delete every bucket created during the lab.

## Security notes

- RDS not publicly accessible; reachable only from `app-sg`.
- S3 Block Public Access enabled; objects private.
- No keys in code, `.gitignore` excludes `.env`, `*.pem`, `.aws/`.
- Before pushing run: `git log -p | grep -iE "password|secret|AKIA"` (must be empty).
