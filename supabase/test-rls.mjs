import { readFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import { PGlite } from '@electric-sql/pglite';

const db = new PGlite();
const alice = '10000000-0000-4000-8000-000000000001';
const bob = '20000000-0000-4000-8000-000000000002';
const hash = 'a'.repeat(64);
await db.exec(`
  create role anon;
  create role authenticated;
  create schema auth;
  create table auth.users(id uuid primary key, email text);
  create table auth.sessions(id uuid primary key, user_id uuid references auth.users on delete cascade, created_at timestamptz);
  create table auth.identities(user_id uuid references auth.users on delete cascade, provider text);
  insert into auth.users values ('${alice}','a@example.invalid'), ('${bob}','b@example.invalid');
  insert into auth.sessions select id, id, now() - interval '1 hour' from auth.users;
  create function auth.jwt() returns jsonb language sql stable as
    $$ select jsonb_build_object('session_id',current_setting('test.sid')) $$;
  create function auth.uid() returns uuid language sql stable as
    $$ select current_setting('test.uid')::uuid $$;
  create schema storage;
  create table storage.buckets(id text primary key, name text, public boolean, file_size_limit bigint);
  create table storage.objects(bucket_id text, name text);
  alter table storage.objects enable row level security;
  grant usage on schema auth, storage to authenticated;
  grant select, insert, update, delete on storage.objects to authenticated;
`);
await db.exec(await readFile(new URL('./migrations/202612140001_profiles.sql', import.meta.url), 'utf8'));
const identity = (id, provider) => db.exec(`insert into auth.identities values ('${id}', '${provider}')`);
await identity(alice, 'email');
await db.exec(await readFile(new URL('./migrations/202612210001_single_identity.sql', import.meta.url), 'utf8'));
await identity(bob, 'google');
await assert.rejects(identity(alice, 'google'), /original sign-in method/);
await assert.rejects(identity(bob, 'email'), /original sign-in method/);
console.log('Blocked same-user linking in both directions.');
await db.exec(await readFile(new URL('./migrations/202612260001_close_account.sql', import.meta.url), 'utf8'));
await db.exec('set role authenticated');
const write = id => db.exec(`insert into public.profile_snapshots(user_id,sha256,counts) values ('${id}','${hash}','{}')`);
const upload = id => db.exec(`insert into storage.objects values ('career-profiles','${id}/${hash}.careerprofile')`);
for (const [user, other] of [[alice,bob],[bob,alice]]) {
  await db.exec(`set test.uid = '${user}'`);
  await write(user);
  await upload(user);
  await assert.rejects(write(other), /row-level security/);
  await assert.rejects(upload(other), /row-level security/);
}
for (const [user, other] of [[alice,bob],[bob,alice]]) {
  await db.exec(`set test.uid = '${user}'`);
  assert.deepEqual((await db.query('select user_id from public.profile_snapshots')).rows,[{user_id:user}]);
  assert.deepEqual((await db.query('select name from storage.objects')).rows,[{name:user+'/'+hash+'.careerprofile'}]);
  assert.equal((await db.query(`update public.profile_snapshots set counts='{}' where user_id='${other}'`)).affectedRows,0);
  await assert.rejects(db.exec(`update storage.objects set name='${other}/${hash}.careerprofile'`), /row-level security/);
  assert.equal((await db.query(`delete from storage.objects where name like '${other}/%'`)).affectedRows,0);
  await assert.rejects(db.exec(`update public.profile_snapshots set user_id='${other}'`),/row-level security/);
}
await db.exec('reset role; set role anon');
await assert.rejects(db.query('select * from public.profile_snapshots'),/permission denied/);
const closeAccount = async email =>
  (await db.query('select public.delete_my_account($1) as result',[email])).rows[0].result;
await assert.rejects(closeAccount('b@example.invalid'), /permission denied/);
await db.exec(`reset role; set test.uid = '${alice}'; set test.sid = '${alice}'; set role authenticated`);
assert.equal(await closeAccount('b@example.invalid'), 'denied');
assert.equal(await closeAccount('a@example.invalid'), 'reauthenticate');
await db.exec(`reset role; update auth.sessions set created_at=now(); set role authenticated`);
assert.equal(await closeAccount('a@example.invalid'), 'delete_backup');
await db.exec('delete from storage.objects');
assert.equal(await closeAccount('a@example.invalid'), 'deleted');
await assert.rejects(upload(alice), /row-level security/);
await db.exec('reset role');
for (const table of ['auth.users','auth.sessions','public.profile_snapshots','storage.objects']) {
  assert.equal((await db.query('select * from ' + table)).rows.length, 1);
}
assert.deepEqual((await db.query('select id from auth.users')).rows,[{id:bob}]);
await db.close();
console.log('RLS passed for two tenants. Zero cross-reads, updates, deletes, inserts or owner changes.');
