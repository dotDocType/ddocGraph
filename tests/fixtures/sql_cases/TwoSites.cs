namespace Demo.Sql;

public class TwoSites
{
    public async Task First()
    {
        await _db.QueryAsync<int>("SELECT * FROM dbo.Pedido");
    }

    public async Task Second()
    {
        await _db.QuerySingleAsync<int>("SELECT * FROM dbo.Pedido");
    }
}
