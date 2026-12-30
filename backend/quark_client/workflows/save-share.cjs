'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { fileSummary } = require('../output.cjs');
const { id } = require('../validation.cjs');
const { writeJournal: writeRecord } = require('../journal.cjs');
const { submitShareTransfer, pollShareTransfer, verifyShareTargets } = require('./manage.cjs');

/** 单文件转存流程。记录不含 Cookie、stoken、文件令牌；重复运行继续原任务。 */
async function saveOneFile(
  client,
  { shareUrl, fid, toParentFid, passcode = '', journalFile, execute = false }
) {
  const pwdId = client.shares.parseUrl(shareUrl);
  id(fid);
  id(toParentFid, 'toParentFid');

  let record;
  if (journalFile && fs.existsSync(journalFile)) {
    record = JSON.parse(fs.readFileSync(journalFile, 'utf8'));
    if (record.pwdId !== pwdId || record.source?.fid !== fid || record.destination !== toParentFid)
      throw new Error('已有记录属于其他转存计划，请核对记录路径');
    if (record.phase === 'verified' && record.savedFile)
      return { phase: record.phase, taskId: record.taskId, file: record.savedFile, destination: record.destination };
    if (!record.taskId && !record.savedFids)
      throw new Error('已有提交意图但没有任务ID，先核对实际结果，不重新提交');
  } else {
    const token = await client.shares.getToken({ pwdId, passcode });
    const source = await client.shares.getInfo({ pwdId, stoken: token.stoken, fid });
    if (source.file_type !== 1 || !source.share_fid_token)
      throw new Error('该流程只处理一个有有效文件令牌的文件');
    const preview = { source: fileSummary(source), destination: toParentFid, count: 1 };
    if (!execute) return { phase: 'preview', ...preview };
    if (!client.transport.allowWrites) throw new Error('写入未启用');
    if (!journalFile) throw new Error('提交转存必须指定 --record 本地记录文件');
    if (path.extname(journalFile).toLowerCase() !== '.json')
      throw new Error('转存记录应使用 .json 文件');

    const before = await client.folders.readChildren(toParentFid);
    record = {
      phase: 'submitting', pwdId, ...preview,
      beforeFids: before.map((item) => String(item.fid)),
      startedAt: new Date().toISOString(),
    };
    await submitShareTransfer(client, {
      pwdId, stoken: token.stoken, sourceParentFid: source.pdir_fid, toParentFid,
      files: [{ fid, token: source.share_fid_token }], journal: journalFile, record,
    });
  }

  await pollShareTransfer(client, record, journalFile, 1);
  const expected = { ...record.source, file_type: 1 };
  const { valid, targets } = await verifyShareTargets(client, record, [expected]);
  if (!valid) throw new Error('目标详情与转存计划不一致，尚未通过核验');
  record.phase = 'verified';
  record.savedFile = fileSummary(targets[0]);
  record.verifiedAt = new Date().toISOString();
  writeRecord(journalFile, record);
  return { phase: record.phase, taskId: record.taskId, file: record.savedFile, destination: record.destination };
}

module.exports = { saveOneFile };
