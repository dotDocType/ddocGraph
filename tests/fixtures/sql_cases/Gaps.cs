namespace Demo.Sql;

public class Gaps
{
    public async Task<IEnumerable<(int Id, Guid Key)>> Read()
    {
        return await _db.QueryAsync<(int Id, Guid Key)>("SELECT Id, Chave FROM dbo.Pedido");
    }

    public async Task Gap()
    {
        await _retry.ExecuteAsync(() => _db.Other("DELETE FROM dbo.Pedido"));
    }

    public async Task Wrapped(string sql)
    {
        await _retry.ExecuteAsync(() => _db.QueryAsync<int>(sql));
    }

    public async Task Guarded()
    {
        await _db.ExecuteAsync("IF @p = 1 DELETE FROM dbo.Fila; IF @p = 2 DELETE FROM dbo.Fila");
    }
}
