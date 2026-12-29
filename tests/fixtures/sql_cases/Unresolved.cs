namespace Demo.Sql;

public class Unresolved
{
    public async Task Helper()
    {
        await _db.QueryAsync<int>(BuildQuery());
    }

    public async Task Foreign(string sql)
    {
        await _db.QueryAsync<int>(sql);
    }

    public async Task Wrapped()
    {
        await _retry.ExecuteAsync(() => _db.QueryAsync<int>("SELECT * FROM dbo.Pedido"));
    }

    public async Task Bare()
    {
        await ExecuteAsync("SET NOCOUNT ON");
    }
}
