// API endpoint for uploading regulation files
// This serverless function receives files, commits them to the repository and
// triggers the processing workflow.
//
// Required environment (Vercel project settings, never in the repo):
//   GITHUB_TOKEN            token with contents + actions write on the repository
//   UPLOAD_TOKEN            shared secret the UI sends as the x-upload-token header
//   GITHUB_BRANCH           branch to commit to and dispatch on (falls back to
//                           VERCEL_GIT_COMMIT_REF, the branch this deployment was built from)
// Optional:
//   UPLOAD_ALLOWED_ORIGINS  comma-separated browser origins allowed to call this
//                           endpoint cross-origin (default: https://willisxu.github.io)

import { Octokit } from '@octokit/rest';
import crypto from 'crypto';
import formidable from 'formidable';
import fs from 'fs';
import path from 'path';

// Disable Next.js body parser for file uploads
export const config = {
  api: {
    bodyParser: false,
  },
};

const OWNER = 'willisXu';
const REPO = 'AILAWFORBEAUTY';
const MAX_FILE_SIZE = 50 * 1024 * 1024; // 50MB
const VALID_JURISDICTIONS = ['EU', 'JP', 'CN', 'CA', 'ASEAN'];
const VALID_ANNEXES = ['II', 'III', 'IV', 'V', 'VI'];
const VERSION_PATTERN = /^[A-Za-z0-9._-]{1,64}$/;
const ALLOWED_EXTENSIONS = {
  pdf: ['.pdf'],
  json: ['.json'],
  html: ['.html', '.htm'],
};

function first(value) {
  return Array.isArray(value) ? value[0] : value;
}

function applyCors(req, res) {
  const allowedOrigins = (process.env.UPLOAD_ALLOWED_ORIGINS || 'https://willisxu.github.io')
    .split(',')
    .map(origin => origin.trim())
    .filter(Boolean);
  const origin = req.headers.origin;

  if (origin && allowedOrigins.includes(origin)) {
    res.setHeader('Access-Control-Allow-Origin', origin);
    res.setHeader('Vary', 'Origin');
  }
  res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'x-upload-token');
  res.setHeader('Access-Control-Max-Age', '600');
}

function tokenMatches(provided, expected) {
  if (typeof provided !== 'string' || provided.length !== expected.length) return false;
  return crypto.timingSafeEqual(Buffer.from(provided), Buffer.from(expected));
}

export default async function handler(req, res) {
  applyCors(req, res);

  if (req.method === 'OPTIONS') {
    return res.status(204).end();
  }

  if (req.method !== 'POST') {
    return res.status(405).json({ error: 'Method not allowed' });
  }

  // Anyone who can call this function can commit to the repository, so it is
  // closed until an operator configures it.
  const expectedToken = process.env.UPLOAD_TOKEN;
  if (!expectedToken) {
    return res.status(503).json({ success: false, error: 'Upload API is not configured (UPLOAD_TOKEN is not set)' });
  }
  if (!tokenMatches(req.headers['x-upload-token'], expectedToken)) {
    return res.status(401).json({ success: false, error: 'Unauthorized: invalid upload token' });
  }

  const branch = process.env.GITHUB_BRANCH || process.env.VERCEL_GIT_COMMIT_REF;
  if (!branch) {
    return res.status(503).json({ success: false, error: 'Upload API is not configured (GITHUB_BRANCH is not set)' });
  }

  let uploadedFile;

  try {
    const form = formidable({ maxFileSize: MAX_FILE_SIZE });

    const [fields, files] = await new Promise((resolve, reject) => {
      form.parse(req, (err, parsedFields, parsedFiles) => {
        if (err) reject(err);
        else resolve([parsedFields, parsedFiles]);
      });
    });

    const jurisdiction = first(fields.jurisdiction);
    const fileType = first(fields.fileType) || 'pdf';
    const annex = first(fields.annex) || '';
    const version = first(fields.version) || '';
    uploadedFile = first(files.file);

    if (!uploadedFile) {
      return res.status(400).json({ error: 'No file uploaded' });
    }

    if (!VALID_JURISDICTIONS.includes(jurisdiction)) {
      return res.status(400).json({
        error: `Invalid jurisdiction. Must be one of: ${VALID_JURISDICTIONS.join(', ')}`
      });
    }

    // annex and version become part of the repository path and of the
    // workflow inputs, so only known-safe values are accepted.
    if (annex && !VALID_ANNEXES.includes(annex)) {
      return res.status(400).json({ error: `Invalid annex. Must be one of: ${VALID_ANNEXES.join(', ')}` });
    }
    if (version && !VERSION_PATTERN.test(version)) {
      return res.status(400).json({ error: 'Invalid version: use 1-64 letters, digits, ".", "_" or "-"' });
    }

    const ext = path.extname(uploadedFile.originalFilename || uploadedFile.newFilename || '').toLowerCase();
    if (!ALLOWED_EXTENSIONS[fileType]) {
      return res.status(400).json({
        error: `Invalid fileType. Must be one of: ${Object.keys(ALLOWED_EXTENSIONS).join(', ')}`
      });
    }
    if (!ALLOWED_EXTENSIONS[fileType].includes(ext)) {
      return res.status(400).json({
        error: `File extension ${ext || '(none)'} does not match fileType ${fileType}`
      });
    }

    const base64Content = fs.readFileSync(uploadedFile.filepath).toString('base64');

    const timestamp = new Date().toISOString().replace(/[-:]/g, '').split('.')[0];
    const filename = `${timestamp}_${annex || 'regulation'}${ext}`;
    const filePath = `data/raw/${jurisdiction}/uploads/${filename}`;

    const octokit = new Octokit({ auth: process.env.GITHUB_TOKEN });

    let sha;
    try {
      const { data } = await octokit.repos.getContent({ owner: OWNER, repo: REPO, path: filePath, ref: branch });
      sha = data.sha;
    } catch (error) {
      // File doesn't exist yet, which is the normal case
    }

    await octokit.repos.createOrUpdateFileContents({
      owner: OWNER,
      repo: REPO,
      path: filePath,
      message: `Upload regulation file: ${jurisdiction} ${annex} (${timestamp})`.replace('  ', ' '),
      content: base64Content,
      branch,
      ...(sha && { sha }),
    });

    const result = { jurisdiction, filename, file_path: filePath, timestamp, branch };

    try {
      await octokit.actions.createWorkflowDispatch({
        owner: OWNER,
        repo: REPO,
        workflow_id: 'process-uploaded-regulation.yml',
        ref: branch,
        inputs: {
          jurisdiction,
          file_type: fileType,
          annex,
          version: version || timestamp,
          file_path: filePath,
        },
      });
    } catch (error) {
      console.error('Workflow dispatch failed after commit:', error);
      // The file is already in the repository: tell the client so it does not re-upload
      return res.status(502).json({
        success: false,
        error: 'File committed but workflow dispatch failed; run "Process Uploaded Regulation" manually',
        message: error.message,
        data: result,
      });
    }

    return res.status(200).json({
      success: true,
      message: 'File uploaded and processing triggered',
      data: result,
    });

  } catch (error) {
    console.error('Error uploading file:', error);
    // formidable sets httpCode (e.g. 413 when maxFileSize is exceeded)
    const status = error.httpCode || 500;
    return res.status(status).json({
      success: false,
      error: status === 413 ? 'File exceeds the 50MB upload limit' : 'Failed to upload file',
      message: error.message,
    });
  } finally {
    if (uploadedFile?.filepath) {
      fs.rm(uploadedFile.filepath, { force: true }, () => {});
    }
  }
}
