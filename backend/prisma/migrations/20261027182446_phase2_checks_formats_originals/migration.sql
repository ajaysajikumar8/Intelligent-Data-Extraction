-- CreateEnum
CREATE TYPE "DateOrder" AS ENUM ('DMY', 'MDY');

-- CreateEnum
CREATE TYPE "DateFormat" AS ENUM ('ISO', 'DMY', 'MDY');

-- CreateEnum
CREATE TYPE "DecimalSeparator" AS ENUM ('DOT', 'COMMA');

-- AlterTable
ALTER TABLE "DocumentLog" ADD COLUMN     "checks" JSONB,
ADD COLUMN     "fileKey" TEXT,
ADD COLUMN     "fingerprint" TEXT,
ADD COLUMN     "originalDeletedAt" TIMESTAMP(3),
ADD COLUMN     "originalExpiresAt" TIMESTAMP(3);

-- AlterTable
ALTER TABLE "Template" ADD COLUMN     "checkSettings" JSONB;

-- AlterTable
ALTER TABLE "Workspace" ADD COLUMN     "dateFormat" "DateFormat" NOT NULL DEFAULT 'ISO',
ADD COLUMN     "dateOrder" "DateOrder",
ADD COLUMN     "decimalSeparator" "DecimalSeparator";

-- CreateIndex
CREATE INDEX "DocumentLog_workspaceId_fingerprint_idx" ON "DocumentLog"("workspaceId", "fingerprint");

-- CreateIndex
CREATE INDEX "DocumentLog_originalExpiresAt_idx" ON "DocumentLog"("originalExpiresAt");

-- Backfill (ADR 018): text stored before this release gets one deadline, 30 days after the
-- release (= when this migration runs). Documents still in flight get theirs when they finish.
UPDATE "DocumentLog"
SET "originalExpiresAt" = NOW() + INTERVAL '30 days'
WHERE "rawInput" IS NOT NULL
  AND "status" NOT IN ('PENDING', 'PROCESSING');
